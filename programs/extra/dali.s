; DALI control device: sends the forward frames the host posts and reads the control gear's backward frames.
; Frames and timing from Microchip AN1465 (DS01465A): 1200 bit/s, Manchester with a 1 as bus low then high, a forward
; frame of a start bit, 8 address bits and 8 data bits, MSb first, a backward frame of a start bit and 8 data bits,
; two stop bits of idle bus after each, and Figure 10's gaps. Runs on any thread.
; Pins, through AN1465 Figure 5's isolated transceiver: TX uo1 (high pulls the bus low, so the low uo pins of reset
; leave it released), RX ui3 (high while the bus is low). sigrok's dali decoder reads either pin with
; polarity=active-high.
; mailbox MIN: a forward frame to send, address byte << 8 | data byte.
; mailbox MOUT: the result of each frame: 0x0000 no backward frame ("no"), 0x01nn the backward frame nn,
;   0x020n bus activity that isn't a backward frame (n: 1 its start bit, 2 a data bit, 3 the stop bits).
; A command that must come twice is posted twice: the copies start 65 Te (27 ms) apart.
; Timing: Te = 416.67 us = 20,833 cycles at 50 MHz. The listen window runs from the end of the first stop bit to 26 Te
; past the stop bits; a pulse shorter than Te/2 is a glitch, and the window runs on 28 Te after it. A data bit is
; sampled 1.5 Te after the last mid-bit edge, in the middle of its first half, and its own mid-bit edge must come
; within 2.5 Te of the last one. Before the first frame, and after any bus activity, the bus must be idle for 26 Te
; before the next frame starts.
.equ TX uo1
.equ RX ui3
.equ MIN 0
.equ MOUT 4
.equ TE 20833                   ; half a bit
.equ TE2 10417                  ; Te / 2
.equ TE3 31250                  ; 1.5 Te
.equ RXMASK 0x0800              ; untilm on the ui bank: RX (ui3) in the mask byte

start:  pcfg  TX, PP            ; this thread owns TX
        put   TX, 0             ; the bus released
        now
        li    R1, TE
        li    R3, TE2
        li    R4, TE3
        li    R6, RXMASK
        goto  quiet             ; 26 Te of idle bus before the first frame

main:   recv  R0, MIN           ; the next forward frame
        now                     ; a fresh D after the wait
        edge  TX, 1, R1         ; the start bit, a 1: the bus low for Te,
        edge  TX, 0, R1         ; then high for Te
        ldi   R2, 16
bit:    shl16 R0, -, -          ; T = the next bit, MSb first
        edge  TX, T, R1         ; first half: the bus low for a 1, high for a 0
        edge  TX, !T, R1        ; second half: the other level
        djnz  R2, bit
        edge  TX, 0, R1         ; the bus released at the end of the last bit: D = F
        tick  R1
        tick  R1                ; F + 2 Te: the first stop bit is over, and the echo of our last edge with it
wait0:  ldi   R2, 28            ; listen up to F + 30 Te, or 28 Te after a glitch
wait:   until RX, 1, R1         ; a start bit pulls the bus low: RX rises
        jt    rx
        djnz  R2, wait
        ldi   R5, 0             ; no backward frame
        send  R5, MOUT
        goto  main              ; the bus has been idle 28 Te since the first stop bit

rx:     tick  R3                ; Te/2 into the start bit
        get   RX
        jf    wait0             ; the bus is high again: a glitch, not a start bit; listen 28 Te more
        ldi   R5, 1
        until RX, 0, R1         ; the start bit's mid-bit edge, within 1.5 Te of its start
        jf    bad
        ldi   R2, 8
        ldi   R0, 0
        ldi   R5, 2
dbit:   tick  R4                ; the middle of this bit's first half
        shl8  R0, RX, -         ; the bus low there (RX 1) is a 1, shifted in at bit 0
        untilm R6, ui, chg, R1  ; this bit's mid-bit edge, either way
        jf    bad
        djnz  R2, dbit
        ldi   R5, 3
        tick  R4                ; 1.5 Te after the last mid-bit edge the bus is idle,
        get   RX
        jt    bad
        ldi   R2, 4
stop:   until RX, 1, R1         ; and it stays idle for the stop bits
        jt    bad
        djnz  R2, stop
        cp    R5, R0
        lui   R5, 1             ; 0x01nn
        goto  rest
bad:    lui   R5, 2             ; 0x020n
rest:   send  R5, MOUT
quiet:  ldi   R2, 26            ; 26 Te of idle bus: any activity starts the count again
        until RX, 0
qlp:    until RX, 1, R1
        jt    quiet
        djnz  R2, qlp
        goto  main
