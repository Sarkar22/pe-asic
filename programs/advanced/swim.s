; SWIM host for the STM8's single wire interface module (ST UM0470, DocID14024 Rev 4), on one open-drain wire:
; the entry sequence, the synchronization frame, low and high speed, ROTF, WOTF and SRST with parity and
; acknowledge, a NACKed frame sent again, a target byte with wrong parity NACKed, and the communication reset.
; One thread, 512-word memory: 296 words of code and 8 variables at words 501 to 508.
;
; Board: SWIM on io0 in OD with an outside pull-up sized for a rise time under one sampling period of the
; target, 125 ns at its 8 MHz SWIM clock (UM0470 3.9); the program never drives the wire high.
; Host words on M7 (MCMD), (op << 8) | arg; replies on M6 (MRES). A reply word has bit 15 set: 0x8000 done,
; 0x8001 time-out (no edge for TOUT cycles where one was due), 0x8002 a frame NACKed TRIES times, 0x8003 a target
; frame whose header is not 1, 0x80EE an unknown op. A command that fails takes the rest of its host words first.
;   OP_ENTRY 1  entry sequence: the wire low for 16 us, then four pulses at 1 kHz and four at 2 kHz, each high
;               first (UM0470 3.2, Figure 5); then the target's synchronization frame and 400 ns of released
;               wire (3.2 steps 4 and 5). Reply
;   OP_WOTF  2  arg N, 1 to 255. The host then posts @E, then (@H << 8) | @L, then N data bytes, one a word. WOTF,
;               N, @E, @H, @L and the bytes go out as frames (3.5.3), each sent again while the target NACKs it.
;               Reply
;   OP_ROTF  3  arg N. The host then posts @E, then (@H << 8) | @L. Each byte the target sends comes back on M6,
;               then a reply. A byte whose parity is wrong is NACKed, so the target sends it again (3.5.2)
;   OP_HS    4  high-speed bit timing from the next frame: the host first sets HS in SWIM_CSR (7F80h, 3.10.1)
;               with a WOTF. No reply
;   OP_LS    5  low-speed bit timing again. No reply
;   OP_RESET 6  communication reset: the wire low for 128 SWIM clocks, 16 us (3.6), then the synchronization
;               frame; low speed. Reply
;   OP_SRST  7  the SRST command (3.5.1). Reply
; Bits (3.3, 3.9 Table 3 scaled from its 100 ns sampling period to the 8 MHz SWIM clock): a 1 is 13 cycles low
; (260 ns), a 0 is 125 cycles low at low speed (2.5 us) and 50 at high speed (1 us), each bit 138 or 63 cycles
; long. The target's bits are read 53 (low speed) or 22 (high speed) cycles after their falling edge. A wait for
; an edge gives up after TOUT cycles, 120 us; the start of a ROTF byte after 100 of them, 12 ms.
;
; First written on 2026-10-31 from sections 1 to 11 of docs/ISA.md alone, and ported to today's instruction set
; on 2026-11-29: the labels txw and rxw are now txack and rxwait, because section 5.9 made both instruction
; names, and a command that fails no longer leaves its host words behind to run as commands, and its reply has
; bit 15 set: before, a WOTF that gave up left its data words in M7, and the reply of a ROTF that gave up could be
; read as a data byte. The bit timing and the protocol are as they were.
.equ SW   io0
.equ MCMD 7
.equ MRES 6

; 50 MHz cycles. Short low 13, long low 125 (LS) or 50 (HS), gap 13 after the long low.
.equ L1     13
.equ DL_LS  112
.equ DL_HS  37
.equ GAP    13
.equ NS_LS  53
.equ NS_HS  22
.equ TOUT   6000
.equ TRIES  32

.equ OP_ENTRY 1
.equ OP_WOTF  2
.equ OP_ROTF  3
.equ OP_HS    4
.equ OP_LS    5
.equ OP_RESET 6
.equ OP_SRST  7

; variables live at the end of memory
.equ VDATA 501
.equ VBITS 502
.equ VTRY  503
.equ VN    504
.equ VRET2 505
.equ VHL   506
.equ VRX   507
.equ VOWE  508          ; host words still owed for this WOTF or ROTF

start:  pcfg  SW, OD
        now
        ldi   R6, 1
        ldi   R0, 0
        li    R2, VOWE
        st    R0, R2
setls:  ldi   R5, DL_LS
        ldi   R3, NS_LS
main:   recv  R0, MCMD
        now
        cp    R1, R0
        swap  R1
        andi  R1, 255
        andi  R0, 255
        cmpi  R1, OP_ENTRY
        jt    doentry
        cmpi  R1, OP_WOTF
        jt    dowotf
        cmpi  R1, OP_ROTF
        jt    dorotf
        cmpi  R1, OP_HS
        jt    seths
        cmpi  R1, OP_LS
        jt    setls
        cmpi  R1, OP_RESET
        jt    doreset
        cmpi  R1, OP_SRST
        jt    dosrst
        li    R0, 0x80EE
        goto  reply

seths:  ldi   R5, DL_HS
        ldi   R3, NS_HS
        goto  main

ok:     li    R0, 0x8000
reply:  send  R0, MRES
        goto  main

; an error ends the command: the host words it still owes are taken and dropped, so none of them runs as a
; command, and the reply has bit 15 set, so it can't be read as a data byte
tmo:    ldi   R0, 1
        goto  fail
toomany: ldi  R0, 2
        goto  fail
badhdr: ldi   R0, 3
fail:   li    R2, VOWE
        ld    R1, R2
drain:  cmpi  R1, 0
        jt    fail2
        recv  R4, MCMD
        subi  R1, 1
        goto  drain
fail2:  st    R1, R2
        lui   R0, 0x80
        goto  reply

; the next host word of a command, counted off VOWE
rcv:    recv  R0, MCMD
        li    R2, VOWE
        ld    R1, R2
        subi  R1, 1
        st    R1, R2
        ret

; ---- entry sequence: 16 us low, 4 pulses at 1 kHz, 4 at 2 kHz, high first
doentry:
        now
        li    R1, 800
        edge  SW, 0, 16
        edge  SW, 1, R1
        li    R1, 25000
        ldi   R2, 4
e1:     edge  SW, 0, R1
        edge  SW, 1, R1
        djnz  R2, e1
        li    R1, 12500
        ldi   R2, 4
e2:     edge  SW, 0, R1
        edge  SW, 1, R1
        djnz  R2, e2
        call  syncw
        goto  ok

; ---- wait for the 128-clock sync frame, then at least 300 ns
syncw:  tick  8
        li    R2, 30000
        ldi   R1, 20
s1:     until SW, 0, R2
        jt    s2
        djnz  R1, s1
        goto  tmo
s2:     until SW, 1, R2
        jf    tmo
        tick  20
        ret

; ---- communication reset: 128 clocks low, target answers with a sync frame
doreset:
        now
        li    R1, 800
        edge  SW, 0, 16
        edge  SW, 1, R1
        call  syncw
        ldi   R5, DL_LS
        ldi   R3, NS_LS
        goto  ok

dosrst: ldi   R0, 0x00
        ldi   R1, 3
        call  txf
        goto  ok

; ---- one frame host to target, with retry on NACK.
;      R0[7:0] payload with its first bit in bit 7, R1 number of bits.
;      Returns through R4 right after the ACK sample, with R7 = TOUT, so a caller
;      that listens next is not late. A caller that transmits next pays R5 at txf0.
txf:    cp    R4, R7
        li    R2, VDATA
        stp   R0, R2
        stp   R1, R2
        ldi   R7, TRIES
        st    R7, R2
txf0:   now
        ldi   R2, 0
        clrt
        edge  SW, 0, R5       ; the bit before this may still be running
        edge  SW, T, L1
        edge  SW, 1, R5
txf1:   shl8  R0, -, -
        xort  R2, R6          ; R6 = 1: bit 0 of R2 toggles when T is 1
        edge  SW, 0, GAP
        edge  SW, T, L1
        edge  SW, 1, R5
        djnz  R1, txf1
        li    R7, TOUT
        bt    R2, 0
        edge  SW, 0, GAP
        edge  SW, T, L1
        jt    txack           ; a 1 has already released the wire
        edge  SW, 1, R5
txack:  until SW, 1, R7       ; see our own release first
        jf    tmo
        until SW, 0, R7
        jf    tmo
        tick  R3
        get   SW
        jf    txnak
        jr    R4
txnak:  until SW, 1, R7
        jf    tmo
        tick  GAP
        li    R2, VTRY
        ld    R0, R2
        subi  R0, 1
        st    R0, R2
        cmpi  R0, 0
        jt    toomany
        li    R2, VDATA
        ldp   R0, R2
        ld    R1, R2
        goto  txf0

; ---- N, @E, @H. R0 = N on entry. Host posts @E then (@H<<8 | @L).
;      @L is left in VHL for the caller to send.
txhdr:  li    R2, VRET2
        st    R7, R2
        ldi   R1, 8
        call  txf
        call  rcv
        ldi   R1, 8
        call  txf
        call  rcv
        li    R2, VHL
        st    R0, R2
        swap  R0
        ldi   R1, 8
        call  txf
        li    R2, VHL
        ld    R0, R2
        li    R2, VRET2
        ld    R7, R2
        ldi   R1, 8
        ret

; ---- WOTF: bytes arrive in M7
dowotf: li    R2, VN
        st    R0, R2
        cp    R1, R0
        addi  R1, 2           ; @E, @H@L and N data words to come
        li    R2, VOWE
        st    R1, R2
        ldi   R0, 0x40        ; 010
        ldi   R1, 3
        call  txf
        li    R2, VN
        ld    R0, R2
        call  txhdr
        call  txf             ; @L
wl:     call  rcv
        ldi   R1, 8
        call  txf
        li    R2, VN
        ld    R0, R2
        subi  R0, 1
        st    R0, R2
        cmpi  R0, 0
        jf    wl
        goto  ok

; ---- ROTF: bytes go out in M6, then a status word
dorotf: li    R2, VN
        st    R0, R2
        ldi   R1, 2           ; @E and @H@L to come
        li    R2, VOWE
        st    R1, R2
        ldi   R0, 0x20        ; 001
        ldi   R1, 3
        call  txf
        li    R2, VN
        ld    R0, R2
        call  txhdr
        li    R2, VRX
        ldi   R7, TRIES
        st    R7, R2
        li    R7, rxf
        goto  txf             ; @L, then straight into rxf with R7 = TOUT
rxf:    ldi   R1, 100
rxwait: until SW, 0, R7
        jt    rxh
        djnz  R1, rxwait
        goto  tmo
rxh:    tick  R3
        get   SW
        jf    badhdr
        ldi   R1, 8
rxb:    until SW, 0, R7       ; a timed wait falls through; a lost pulse is caught below
        tick  R3
        shl16 R0, SW, -
        until SW, 1, R7
        djnz  R1, rxb
        until SW, 0, R7       ; parity bit: a lost pulse leaves nothing here to wait for
        jf    tmo
        tick  R3
        shl16 R0, SW, -
        tick  R5              ; rest of the parity bit; the fold runs while it is pending
        bt    R0, 0           ; fold data and parity: T = 1 means bad
        bx    R0, 1
        bx    R0, 2
        bx    R0, 3
        bx    R0, 4
        bx    R0, 5
        bx    R0, 6
        bx    R0, 7
        bx    R0, 8
        jt    rxnak
        shr16 R0, -, -        ; drop the parity bit
        andi  R0, 255
        send  R0, MRES        ; a full mailbox holds the ACK back
        li    R2, VN
        ld    R1, R2
        subi  R1, 1
        st    R1, R2
        cmpi  R1, 0
        jt    rxlast
        ldi   R1, 100
        now
        sett
        edge  SW, 0, GAP
        edge  SW, T, L1
        until SW, 1, R7
        until SW, 0, R7       ; the next header can start right after our ACK
        jt    rxh
        goto  rxwait
rxlast: now
        sett
        edge  SW, 0, GAP
        edge  SW, T, L1
        until SW, 1, R7
        jf    tmo
        goto  ok
rxnak:  li    R2, VRX
        ld    R0, R2
        subi  R0, 1
        st    R0, R2
        cmpi  R0, 0
        jt    toomany
        now
        clrt
        edge  SW, 0, GAP
        edge  SW, T, L1
        edge  SW, 1, R5
        until SW, 1, R7
        jf    tmo
        goto  rxf
