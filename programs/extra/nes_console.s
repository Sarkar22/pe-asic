; NES console reading a standard gamepad (a CD4021B shift register, TI SCHS024C): the latch on uo1, the clock on
; uo2, the pad's data line on ui3. Each frame: the latch high for 12 us, 6 us later the first of 8 clock pulses,
; each 6 us low and 6 us high, the clock idling high and its rising edge shifting the register; a frame every
; 833,332 cycles, 60.0001 Hz at 50 MHz. These are the figures quoted in the nesdev BBS thread "NES (vs. SNES)
; controller timing?" (t12565), with the clock's polarity from the nesdev wiki's "Standard controller"; no
; first-hand document of the console gives them. They sit inside the CD4021B's limits at 5 V (p. 3-40): the latch
; 75 times tWH, its fall 12 us before the first rising clock edge (tREM 280 ns), clock pulses 33 times tW, 83 kHz
; against fCL 3 MHz.
; Each bit is read by the event that commits the rising clock edge: the sample is the pad 3 cycles before that
; edge reaches it (section 5.7), 11.94 us after the rising edge before it and 23.94 us after the latch rises for
; the first bit, so the pad's data may settle that late (tPD is 320 ns at most). The byte read goes out on
; io0..io7 as wire levels, A on io0 and Right on io7, a pressed button 0, and uo4 toggles once it is there. One
; thread, 67 words.
; Board: the pad's port is 5 V and the chip's pads 3.3 V, so the board shifts levels or runs the pad at 3.3 V,
; where a CD4021B is slower than the 5 V figures above.
;
; First written on 2026-10-31 from sections 1 to 11 of docs/ISA.md alone, and ported to today's instruction set
; on 2026-11-29 with no change to the code.
.equ LP  uo1
.equ CP  uo2
.equ DIN ui3
.equ STB uo4
.equ H 300
start:  pcfg  LP, PP
        pcfg  CP, PP
        pcfg  STB, PP
        pcfg  io0, PP
        pcfg  io1, PP
        pcfg  io2, PP
        pcfg  io3, PP
        pcfg  io4, PP
        pcfg  io5, PP
        pcfg  io6, PP
        pcfg  io7, PP
        put   LP, 0
        put   CP, 1
        put   STB, 0
        ldi   R0, 0
        put8  R0, io
        now
        li    R6, 300
        li    R5, 600
        li    R4, 300
        li    R3, 30000
        ldi   R7, 0
        tick  100
        now
frame:  edge  LP, 1, 16
        edge  LP, 0, R5
        edge  CP, 0, R4
        edge  CP, 1, R6
        shr8  R0, DIN, -
        edge  CP, 0, R6
        edge  CP, 1, R6
        shr8  R0, DIN, -
        edge  CP, 0, R6
        edge  CP, 1, R6
        shr8  R0, DIN, -
        edge  CP, 0, R6
        edge  CP, 1, R6
        shr8  R0, DIN, -
        edge  CP, 0, R6
        edge  CP, 1, R6
        shr8  R0, DIN, -
        edge  CP, 0, R6
        edge  CP, 1, R6
        shr8  R0, DIN, -
        edge  CP, 0, R6
        edge  CP, 1, R6
        shr8  R0, DIN, -
        edge  CP, 0, R6
        edge  CP, 1, R6
        shr8  R0, DIN, -
        put8  R0, io
        nott
        addi  R7, 1
        bt    R7, 0
        put   STB, T
        tick  40
        li    R2, 17876
        tick  R2
        ldi   R2, 27
fl:     tick  R3
        djnz  R2, fl
        goto  frame