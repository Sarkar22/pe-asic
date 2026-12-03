; S/PDIF transmitter (IEC 60958, consumer format) on the shift unit: a stereo stream of 24-bit samples from a table in
; memory, at 22.05 kHz.  One thread, 512-word memory.
;
; Pin: SPDIF uo6 in PP, on output A.  An optical transmitter module with a 3.3 V logic input takes the line as it
; is; a coaxial output needs a divider to 0.4 to 0.6 V peak to peak into 75 ohms (ST AN5073, Table 1).  The line
; idles low.
; Memory, written by the host before it posts a count:
; - TABLE (256 up): 64 frames, four words each: the left sample's bits 15-0, its bits 23-16 (in bits 7-0 of the
;   word; bits 15-8 are not read), then the right sample the same way.  The stream sends frame 0 first and wraps.
; - CSB (232 up): the channel status block, 12 words, block bit k in bit k mod 16 of word k / 16, sent in the C bit
;   of both subframes of frame k of every block.  The image holds a consumer block: PCM audio, copy permitted, no
;   pre-emphasis, mode 0, category general, source and channel unspecified, 22.05 kHz, clock Level II, 24-bit words.
; Host: MIN takes a frame count N (1 to 65535).  The thread sends N frames, the first a block start, then lets the
; line idle; then MOUT gets the send's underrun flag, TXUR (5.9.4) in bit 7, which is 0 when every word went out on
; time, and MIN takes the next count.  A send that ran out of words inside the stream would end there (5.9.5), and
; the thread would then wait at a later txw, so MOUT would never answer; at the rates below that doesn't happen.
;
; The line, as Cirrus Logic AN22 rev 2 and the TI DIX4192 data sheet (SBFS031F, 9.3.4) give it: a frame is two
; subframes, channel A then B; a block is 192 frames.  A subframe is 32 time slots, each two unit intervals (UI):
; slots 0-3 a preamble, slots 4-27 the 24-bit sample LSB first, then V, U, C and P, with P making slots 4-31 hold an
; even number of ones.  Slots 4-31 are biphase mark: a change at every slot's start and another in its middle for a
; 1.  The preambles break that on purpose: after a low level X is 11100010, Y 11100100 and Z 11101000 (one level per
; UI; inverted after a high level), Z on channel A of frame 0 of a block, X on channel A elsewhere, Y on channel B.
;
; How each step holds (section numbers are docs/ISA.md):
; - Toggle coding (5.9.3): SYMS 0 with TGLA 1 and output A's code 0 makes each bit of a word one UI that changes the
;   line if the bit is 1 and holds it if 0.  So a data bit b is the pair 1, b, and the preambles are 10011100 (Z),
;   10010011 (X) and 10010110 (Y), the same after a high or a low level.  The unit's biphase-mark mode can't make
;   the preambles: a symbol depends only on its own bit.
; - The UI (5.9.5): TPER 17 with TFRAC 183 is 17 + 183/256 cycles, 354.30 ns, so a frame is 2267.5 cycles and the
;   rate 22050.7 Hz, +33 ppm from 22.05 kHz at 50 MHz; the half bits fall on the cycle grid, 17 or 18 cycles, with
;   no drift.  Other rates change TPER and TFRAC only, with the host writing a block that declares the rate: 32 kHz
;   is TPER 12 TFRAC 53 (exact), 44.1 kHz TPER 8 TFRAC 220 (-188 ppm), 48 kHz TPER 8 TFRAC 35 (+160 ppm), all
;   inside clock Level II's 1000 ppm (AN22, Table 5).
; - Edge timing: every edge is on the 20 ns cycle grid, up to half a cycle from where the UI puts it: 0.028 UI peak at
;   22.05 kHz, 0.041 at 32 kHz, 0.056 at 44.1 kHz and 0.062 at 48 kHz, in a pattern that repeats far above 700 Hz.  A
;   receiver built to the AES3 jitter tolerance takes about 0.125 UI there (TI DIX4192 data sheet, Figure 16).  EBU
;   Tech 3250-E (6.2.5.1) asks a professional transmitter for under 0.025 UI; IEC 60958-3's consumer figure isn't
;   public.
; - Words (5.9.4): a subframe is 64 UI, sent as words of 16, 16, 16 and 15 bits, LSB first (TMSB 0), and the parity
;   bit's second half.  Word 0 is the preamble and slots 4-7, word 1 slots 8-15, word 2 slots 16-23, word 3 slots
;   24-30 and the first half of slot 31.  Each is 0x5555 (the 1 that starts every slot) with the data bits put in
;   the odd positions by bt and bs; word 0's low byte is the preamble.
; - Parity (5.9.7, Parity): the CRC register at width 1 (CW 0, POLYHI 0x8000, CINIT 0, CXOR 0) on the send half
;   (CMODE 1, CTX 1) is the XOR of the covered bits.  Words 0 to 2 are of kind crc and word 3 of kind fcs, so the
;   register covers the subframe's 63 UI: the preamble's toggles XOR to 0, each of the 27 data slots gives 1 XOR its
;   bit, and slot 31's first half a 1, which leaves the XOR of slots 4-30, the even parity bit P.  The append sends
;   it as one more UI, toggling the line for a 1: P's second half.  The register starts again after the append, so
;   each subframe's parity is its own.  Each subframe also ends at the level it started: its toggles are even.
; - The feed (5.9.4, 5.9.5): one word waits in the buffer behind the one being sent, and txw blocks until it can
;   go in.  A word lasts 16 UI, 283 cycles or 70 slots, and the thread spends about 147 slots a frame of 567 (146
;   of 260 at 48 kHz), so each word is in the buffer long before the unit needs it, at every alignment.
; - The start (5.9.1, 5.9.5): a word of 16 zero bits of no kind goes in first, the send is armed, and now commits
;   it: the line stays at its idle level for those 16 UI, while the first subframe's words go in behind it.
; - The end: the last word is marked last, so after the appended parity bit the line shows IDLEA, low, which is the
;   level every subframe ends at; no edge follows the last subframe.  The thread waits for the send to end
;   (status bit 5) before it answers.
; - The C bit: every 16 frames R3 takes the next channel status word, at frames where R4 is a multiple of 64 words
;   (the table is 64-aligned and 16 frames are 64 words); after each frame shr16 moves the next bit into bit 0.
;   When R5 has passed the block's 12 words, the frame is a block start: Z, and R5 starts the block again.  192
;   frames are three passes of the table, so the table's frame 0 is always a block's frame 0.
.equ SPDIF uo6
.equ MIN   0
.equ MOUT  1
.equ TPER  17
.equ TFRAC 183
.equ TABLE 256
.equ CSB   232
.equ PZ    0x5539           ; word 0 bases: the preamble's toggles, LSB first, and 0x55 for slots 4-7
.equ PX    0x55C9
.equ PY    0x5569
start:  sstop txrx              ; a unit isn't reset when its thread starts
        pcfg  SPDIF, PP
        put   SPDIF, 0          ; the line idles low
        now
        ldi   R0, 0x08
        scfg  R0, TXMODE        ; SYMS 0, TMSB 0, TGLA 1, IDLEA 0, no tail levels used
        ldi   R0, 0
        scfg  R0, TXMAP         ; output A's code for symbol 0: the bit
        ldi   R0, TPER
        scfg  R0, TXPER
        li    R0, TFRAC << 8
        scfg  R0, TXTAIL        ; TAIL 0, TFRAC in bits 15:8
        li    R0, 0x8000
        scfg  R0, POLYHI        ; x + 1: the register's top bit is the running XOR
        ldi   R0, 0
        scfg  R0, POLYLO
        li    R0, 0x0280
        scfg  R0, CODING        ; CW 0, CINIT 0, CXOR 0, CMODE 1, CTX 1, no stuffing
        sstop tx                ; output A shows IDLEA, low
        smap  SPDIF, A
        now                     ; the pin follows output A from here
count:  recv  R6, MIN           ; N frames
        li    R4, TABLE
        ldi   R5, CSB + 12      ; past the block's end, so the first frame starts a block
        ldi   R0, 0
        txw   R0, 16            ; 16 UI of the idle level ahead of the first preamble
        sgo   tx
        now                     ; the send starts at this commit
frame:  li    R0, PX
        tsti  R4, 63            ; a multiple of 16 frames into the table: the next channel status word
        jt    have
        cmpi  R5, CSB + 12
        jf    next
        ldi   R5, CSB           ; frame 0 of a block
        li    R0, PZ
next:   ldp   R3, R5
have:   call  subfr             ; channel A
        txw   R0, 15, fcs
        li    R0, PY
        call  subfr             ; channel B, the same C bit
        cmpi  R6, 1
        jt    final
        txw   R0, 15, fcs
        shr16 R3, -, -          ; the next frame's C bit
        andi  R4, 255           ; 512 wraps to 256
        lui   R4, 1
        subi  R6, 1
        goto  frame
final:  txw   R0, 15, fcs, last
        ldi   R1, 0
done:   sstat R0                ; TXUR is sticky and cleared by the read, so collect it
        or    R1, R0
        bt    R0, 5             ; the send half is busy until the appended bit ends
        jt    done
        andi  R1, 128
        send  R1, MOUT
        goto  count

; one subframe: R0 holds word 0's base on entry; words 0 to 2 go out, and word 3 comes back in R0 for the caller,
; which marks the stream's last one.  R4 points at the sample (and moves on by 2), R3 bit 0 is the C bit.
subfr:  ldp   R1, R4            ; sample bits 15-0
        ldp   R2, R4            ; sample bits 23-16
        bt    R1, 0             ; slots 4-7: sample bits 0-3 at bits 9, 11, 13, 15
        bs    R0, 9
        bt    R1, 1
        bs    R0, 11
        bt    R1, 2
        bs    R0, 13
        bt    R1, 3
        bs    R0, 15
        txw   R0, 16, crc
        li    R0, 0x5555        ; slots 8-15: sample bits 4-11
        bt    R1, 4
        bs    R0, 1
        bt    R1, 5
        bs    R0, 3
        bt    R1, 6
        bs    R0, 5
        bt    R1, 7
        bs    R0, 7
        bt    R1, 8
        bs    R0, 9
        bt    R1, 9
        bs    R0, 11
        bt    R1, 10
        bs    R0, 13
        bt    R1, 11
        bs    R0, 15
        txw   R0, 16, crc
        li    R0, 0x5555        ; slots 16-23: sample bits 12-19
        bt    R1, 12
        bs    R0, 1
        bt    R1, 13
        bs    R0, 3
        bt    R1, 14
        bs    R0, 5
        bt    R1, 15
        bs    R0, 7
        bt    R2, 0
        bs    R0, 9
        bt    R2, 1
        bs    R0, 11
        bt    R2, 2
        bs    R0, 13
        bt    R2, 3
        bs    R0, 15
        txw   R0, 16, crc
        li    R0, 0x5555        ; slots 24-30 and slot 31's first half: bits 20-23, V 0, U 0, C, then the 1
        bt    R2, 4
        bs    R0, 1
        bt    R2, 5
        bs    R0, 3
        bt    R2, 6
        bs    R0, 5
        bt    R2, 7
        bs    R0, 7
        bt    R3, 0
        bs    R0, 13
        ret

; the channel status block: consumer (bit 0 = 0), PCM (bit 1 = 0), copy permitted (bit 2), no pre-emphasis, mode 0,
; category general, source and channel unspecified, 22.05 kHz (bit 26; bits 24-27 are 0010), clock Level II (bits
; 28-29 00), a maximum of 24 bits (bit 32) and 24 bits (bits 33-35 101), original rate not indicated, the rest 0
.org CSB
        .data 0x0004
        .data 0x0400
        .data 0x000B
        .data 0
        .data 0
        .data 0
        .data 0
        .data 0
        .data 0
        .data 0
        .data 0
        .data 0
