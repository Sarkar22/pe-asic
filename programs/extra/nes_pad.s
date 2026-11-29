; NES gamepad: the chip in place of the pad's CD4021B shift register (TI SCHS024C, Fig. 2). The console's latch on
; ui3 (the register's P/S), its clock on ui4, the data line on uo1 (Q8). The host posts the buttons to MBTN, this
; thread's own inbox word (section 5.6: M0 for thread 0, so the program is assembled with MBTN set to its thread),
; as wire levels, A in bit 0 up to Right in bit 7, a pressed button 0 (nesdev wiki, "Standard controller").
; The latch's rise puts A on the data line; each rising clock edge after the latch falls moves the next button onto
; it, and after the eighth the serial input, grounded, so 0 until the next latch. The buttons are those posted
; before the latch rises: a post that comes while the latch is high counts from the next latch.
; Each change of the data line is pre-armed and lands 3 cycles after the latch or clock edge reaches its pin
; (section 5.7), against the CD4021B's tPD of 320 ns at 5 V (p. 3-40), also with a latch of the part's minimum
; width, 160 ns, and clock pulses of 180 ns. A first rising clock edge 9 to 12 cycles after the latch falls, where
; the part asks 280 ns (tREM, 14 cycles), moves it 4 to 7 cycles after the edge, inside tPD. The limits: a clock
; period under 24 cycles, 2.08 MHz, outruns the program (the part takes 3 MHz, fCL), and a latch in the middle of a
; frame puts A back up to 32 cycles after its rise, past tPD, with the next bit on the line until then. One thread,
; 38 words.
; Board: the console's port is 5 V and the chip's pads 3.3 V, so the board shifts the latch and the clock down and
; the data line up.
;
; First written on 2026-10-31 from sections 1 to 11 of docs/ISA.md alone, and ported to today's instruction set
; on 2026-11-29 with one fix: the buttons are taken while the program waits for the latch, and A is prepared before
; it, where the old program took them after the latch's rise and moved A about 26 cycles later, past tPD, and
; missed the first clock pulse after a latch of the part's minimum width. So the host now posts to the thread's
; inbox, which ends that wait.
.equ LT  ui3
.equ CK  ui4
.equ Q   uo1
.equ MBTN 0
start:  pcfg  Q, PP
        put   Q, 1
        now
        ldi   R3, 0xFF        ; wire levels, all released
        li    R5, 0x1800      ; mask latch and clock, pattern 0: ne fires on clock or latch high
        li    R6, 0x1810      ; pattern clock high, latch low: ne fires on clock low or latch high
waitl:  bt    R3, 0
        put   Q, T            ; A prepared
        cp    R0, R3
        shr8  R0, -, -        ; R0 bit 0 is B, ready before the latch
        ldi   R1, 7
        until LT, 1, inbox    ; the latch rise commits A, 3 cycles pad to pad; new buttons end it with T = 0
        jf    newb
        until LT, 0
loop:   untilm R6, ui, ne     ; clock low, or latch
        shr8  R0, -, Q        ; next bit prepared
        untilm R5, ui, ne     ; clock rise commits it, or latch
        get   LT
        jt    relat
        djnz  R1, loop
        untilm R6, ui, ne
        put   Q, 0            ; serial in is grounded
        untilm R5, ui, ne     ; eighth rise
        get   LT
        jf    waitl
relat:  bt    R3, 0           ; a latch in the middle of a frame: A again, and the frame starts over
        put   Q, T
        now
        cp    R0, R3
        shr8  R0, -, -
        ldi   R1, 7
        until LT, 0
        goto  loop
newb:   tryrecv R0, MBTN
        cp    R3, R0
        goto  waitl
