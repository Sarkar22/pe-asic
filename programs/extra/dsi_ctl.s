; DSI control unit, by Tridonic's DSI specification V2.0 (2001): each value the host posts goes out as one forward
; frame on DSI, through a non-inverting line driver to the bus, so high on the pin is logic 1.
; A frame (4.2): the start bit, high for one transmission bit; the value's 8 bits, most significant first, each as
; the bit then its inverse (4.1: a 1 is high then low); 4 stop bits, low. A transmission bit is TA + TB = 41,667
; cycles, 833.34 us at 50 MHz (3.1: 833.3 us +-10%), as two deadline steps, since one step is at most 32,767.
; The line idles low (3.1). From the start of the stop bits it stays low for NGAP steps of TB, 8.33 ms, before the
; program takes the next value, and for as long after the program starts; the start bit then rises TA and a few
; cycles after the value is taken. So frames are at least 5.41 ms apart, from the end of the stop bits (4.2: at least
; 5 ms), and the first start bit comes at least 8.75 ms after the program starts.
; MIN (M0): a value 0 to 255 in the low byte, one frame each; the high byte is ignored. The host may post as fast as
; the mailbox takes words: the program takes the next one only after the settling time.
.equ DSI uo1
.equ MIN 0
.equ TA 20834
.equ TB 20833
.equ NGAP 20

start:  pcfg  DSI, PP
        put   DSI, 0
        now                     ; the line idles low
        li    R5, TA
        li    R6, TB
gap:    ldi   R2, NGAP          ; the stop bits and the settling time
wait:   tick  R6
        djnz  R2, wait
        recv  R0, MIN
        now
        edge  DSI, 1, R5        ; the start bit
        tick  R6
        ldi   R1, 8
bit:    shl8  R0, -, -          ; T: the next bit, most significant first
        edge  DSI, T, R5        ; the bit
        tick  R6
        edge  DSI, !T, R5       ; its inverse
        tick  R6
        djnz  R1, bit
        edge  DSI, 0, R5        ; the stop bits
        goto  gap
