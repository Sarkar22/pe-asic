; AVR PDI programmer for ATxmega parts (Atmel XMEGA AU manual 8331F, chapter 32): the PDI physical layer on
; PDI_CLK (the target's Reset pin) uo1 and PDI_DATA io0, one thread, half period H = 6 cycles, 4.17 MHz at 50 MHz.
; It moves frames and leaves the instructions (32.5.6) to the host. 512-word memory: 178 words, unrolled.
;
; Board: PDI_DATA on io0, driven push-pull while the programmer sends and let go while it reads; the target keeps
; the level with its bus keeper (32.3.8).
; Host words on M7 (MCMD), (op << 8) | arg:
;   OP_EN   1  enable (32.3.1): PDI_DATA driven low for 10 us, then high for 10 us, longer than the reset pulse
;              the target's datasheet names, then 20 PDI_CLK cycles at HS with PDI_DATA still high (the manual asks
;              for 16, the first within 100 us of the high). The low starts the sequence afresh, also for a PDI that
;              a slow clock disabled (32.3.2)
;   OP_TX   2  arg goes out as one frame (32.3.3, Figure 32-4), after one IDLE bit: start bit, 8 data bits least
;              significant first, even parity, two stop bits. Each bit is set up on the falling edge of PDI_CLK and
;              sampled by the target on the rising one (32.3.4)
;   OP_RX   3  PDI_DATA let go, then arg frames read. Each comes back on M6 (MRES) as (flags << 8) | data: flag bit
;              8 the parity is wrong, flag bit 9 one or both stop bits are low, a frame error (32.3.6); 0x8000 if
;              no start bit came within NOSTART clocks at HS (the target's guard time, 32.3.7, is up to 128)
;   OP_IDLE 4  arg IDLE bits, PDI_DATA driven high
;   OP_BRK  5  arg bits low, a BREAK if arg is 12 or more (32.3.3), then 2 high bits. Two BREAKs, as two OP_BRK,
;              bring the target back from any state (32.3.6, 32.5.4)
; PDI_CLK runs only inside a command and idles high between commands, so the host keeps commands closer than
; 100 us, or sends IDLE bits, while the PDI is to stay enabled: a clock below about 10 kHz disables it (32.3.2).
; Each received bit is taken by the event that commits the falling edge ending it, so the sample is the pad
; H - 3 cycles after the rising edge (section 5.7). The target sets its data up on the falling edge for the rising
; one (32.3.4); the program also takes data that reaches the pad up to 2H - 3 cycles, 180 ns, after the falling
; edge. The search for a start bit runs at HS = 10 cycles a half period.
;
; First written on 2026-10-31 from sections 1 to 11 of docs/ISA.md alone, and ported to today's instruction set
; on 2026-11-29 with four fixes against the manual: a received frame now has flag 9 set when its first stop bit
; is low (the old code tested the second stop bit only, its test of the first was overwritten); every frame sent
; now has an IDLE bit before its start bit, so that one follows each read (32.3.7); the enable now begins with
; PDI_DATA low, where the old one found PDI_DATA already high since the program started, so that its first clock
; came more than 100 us after the high if the host waited that long, and a PDI disabled by a slow clock was never
; enabled again (32.3.1); and a BREAK's first low is now set up on the falling edge of PDI_CLK, as every bit is
; (32.3.4), where the old code drove PDI_DATA low with PDI_CLK still high. The code is otherwise as it was,
; unrolled from the same generator at H = 6.
.equ DATA io0
.equ CLK  uo1
.equ MCMD 7
.equ MRES 6
.equ OP_EN   1
.equ OP_TX   2
.equ OP_RX   3
.equ OP_IDLE 4
.equ OP_BRK  5
.equ H  6
.equ HS 10
.equ HF 8
.equ NOSTART 300

start:  pcfg  CLK, PP
        pcfg  DATA, PP
        put   CLK, 1
        put   DATA, 1
        now
        li    R3, 0x1800      ; the two stop bits, bits 11 and 12 of a frame word
main:   recv  R0, MCMD
        cp    R1, R0
        swap  R1
        andi  R1, 255
        andi  R0, 255
        cmpi  R1, OP_TX
        jt    dotx
        cmpi  R1, OP_RX
        jt    dorx
        cmpi  R1, OP_IDLE
        jt    doidle
        cmpi  R1, OP_BRK
        jt    dobrk
        cmpi  R1, OP_EN
        jt    doen
        goto  main

; ---- enable (32.3.1): PDI_DATA low for 10 us, so that the sequence starts afresh, then high for 10 us, then 20
;      clocks with PDI_DATA still high
doen:   put   CLK, 1
        put   DATA, 0
        oe    DATA, 1
        now
        li    R2, 500
        put   DATA, 1
        tick  R2
        tick  R2
        ldi   R2, 20
en1:    edge  CLK, 0, HS
        edge  CLK, 1, HS
        djnz  R2, en1
        goto  main

; ---- IDLE bits, PDI_DATA driven high
doidle: cp    R2, R0
        put   DATA, 1
        oe    DATA, 1
        now
id1:    edge  CLK, 0, HS
        edge  CLK, 1, HS
        djnz  R2, id1
        goto  main

; ---- BREAK: R0 low bits, then 2 high bits. The drive starts at PDI_DATA's level, 1, and the first low is set up
;      on the first falling edge, as every bit is (32.3.4)
dobrk:  cp    R2, R0
        oe    DATA, 1
        now
        put   DATA, 0
br1:    edge  CLK, 0, HS
        edge  CLK, 1, HS
        djnz  R2, br1
        put   DATA, 1
        edge  CLK, 0, HS
        edge  CLK, 1, HS
        edge  CLK, 0, HS
        edge  CLK, 1, HS
        goto  main

; ---- one frame out, after one IDLE bit (32.3.7 asks for at least one when the programmer turns from receiving
;      to sending; it goes before every frame): even parity by folding, then a 13-bit word, least significant
;      bit first, each bit set up on the falling edge of PDI_CLK (32.3.4)
dotx:   bt    R0, 0
        bx    R0, 1
        bx    R0, 2
        bx    R0, 3
        bx    R0, 4
        bx    R0, 5
        bx    R0, 6
        bx    R0, 7
        add   R0, R0
        add   R0, R0
        ori   R0, 1           ; the IDLE bit
        bs    R0, 10          ; parity
        or    R0, R3          ; stop bits
        oe    DATA, 1
        now
        shr16 R0, -, DATA
        edge  CLK, 0, HF
        edge  CLK, 1, H
        shr16 R0, -, DATA
        edge  CLK, 0, H
        edge  CLK, 1, H
        shr16 R0, -, DATA
        edge  CLK, 0, H
        edge  CLK, 1, H
        shr16 R0, -, DATA
        edge  CLK, 0, H
        edge  CLK, 1, H
        shr16 R0, -, DATA
        edge  CLK, 0, H
        edge  CLK, 1, H
        shr16 R0, -, DATA
        edge  CLK, 0, H
        edge  CLK, 1, H
        shr16 R0, -, DATA
        edge  CLK, 0, H
        edge  CLK, 1, H
        shr16 R0, -, DATA
        edge  CLK, 0, H
        edge  CLK, 1, H
        shr16 R0, -, DATA
        edge  CLK, 0, H
        edge  CLK, 1, H
        shr16 R0, -, DATA
        edge  CLK, 0, H
        edge  CLK, 1, H
        shr16 R0, -, DATA
        edge  CLK, 0, H
        edge  CLK, 1, H
        shr16 R0, -, DATA
        edge  CLK, 0, H
        edge  CLK, 1, H
        shr16 R0, -, DATA
        edge  CLK, 0, H
        edge  CLK, 1, H
        goto  main

; ---- R0 frames in. Each sample is taken by the event on the falling edge that ends the bit: S holds the pad
;      3 cycles before that edge reaches it (5.7), H - 3 cycles after the rising edge.
dorx:   cp    R4, R0
        oe    DATA, 0
rxf:    li    R2, NOSTART
        now
srch:   edge  CLK, 0, HS
        getn  DATA
        edge  CLK, 1, HS
        jt    got
        djnz  R2, srch
        li    R0, 0x8000
        send  R0, MRES
        goto  main
got:
        edge  CLK, 0, H
        shr8  R0, DATA, -
        edge  CLK, 1, H
        edge  CLK, 0, H
        shr8  R0, DATA, -
        edge  CLK, 1, H
        edge  CLK, 0, H
        shr8  R0, DATA, -
        edge  CLK, 1, H
        edge  CLK, 0, H
        shr8  R0, DATA, -
        edge  CLK, 1, H
        edge  CLK, 0, H
        shr8  R0, DATA, -
        edge  CLK, 1, H
        edge  CLK, 0, H
        shr8  R0, DATA, -
        edge  CLK, 1, H
        edge  CLK, 0, H
        shr8  R0, DATA, -
        edge  CLK, 1, H
        edge  CLK, 0, H
        shr8  R0, DATA, -
        edge  CLK, 1, H
        edge  CLK, 0, H
        shr8  R1, DATA, -
        edge  CLK, 1, H
        edge  CLK, 0, H
        shr8  R1, DATA, -
        edge  CLK, 1, H
        edge  CLK, 0, H
        shr8  R1, DATA, -
        edge  CLK, 1, H
        bt    R0, 0           ; parity: data and parity bit, even
        bx    R0, 1
        bx    R0, 2
        bx    R0, 3
        bx    R0, 4
        bx    R0, 5
        bx    R0, 6
        bx    R0, 7
        bx    R1, 5
        andi  R0, 255
        bs    R0, 8           ; flag bit 8: parity wrong
        bt    R1, 6           ; stop bit 1
        ba    R1, 7           ; and stop bit 2
        nott
        bs    R0, 9           ; flag bit 9: one or both stop bits low, a frame error (32.3.6)
        send  R0, MRES
        djnz  R4, rxf
        goto  main
