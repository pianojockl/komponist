% Komponist probe. Included *before* the user's score.
%
% Emits one line per musical event with exact rational moments, plus bar/meter,
% rehearsal marks, lyric syllables, and per-voice lengths. This file contains no
% project-specific data.
%
% Line protocol version. Bump it (and PROBE_VERSION in core/probe.py) whenever
% a record changes shape; the probe cache is keyed on it.
%
%   KVER   version
%   KN     moment staff midi durtext duration file line col
%   KR     moment staff durtext duration file line col
%   KSKIP  moment staff durtext duration file line col
%   KCH    moment durtext duration file line col
%   KBAR   moment number numerator denominator staff
%   KMARK  moment label line
%   LSYL   text moment file line col staff
%   KLEN   variable length
%   KSRC   file            (every source file LilyPond read)
%
% `file` is the origin file exactly as LilyPond reports it ("-" for the main
% file when the score is read from stdin), percent-escaped like staff names.

#(define (kp-print . xs)
   (for-each display xs)
   (newline))

#(kp-print "KVER\t3")

% Music values defined before the user's score: LilyPond's own shortcuts
% (\p, \fermata, ...) must not be reported as part lengths. Store the value
% itself so a score that redefines a built-in name (for example its own
% `right = ...`) is still reported.
#(define kp-builtin-music
   (let ((table (make-hash-table 1024)))
     (module-for-each
      (lambda (sym var)
        (let ((value (variable-ref var)))
          (when (ly:music? value) (hash-set! table sym value))))
      (current-module))
     table))

#(define (kp-frac m)
   (let ((n (ly:moment-main-numerator m))
         (d (ly:moment-main-denominator m)))
     (ly:format "~a/~a" n d)))

#(define kp-scores '())
#(define kp-score-counter 0)
#(define kp-staff-ids '())
#(define kp-staff-counter 0)

#(define (kp-score-context ctx)
   (let loop ((c ctx))
     (cond ((not c) #f)
           ((eq? (ly:context-name c) 'Score) c)
           (else (loop (ly:context-parent c))))))

#(define (kp-score-id ctx)
   (let ((score (kp-score-context ctx)))
     (if (not score)
         -1
         (let ((pair (assq score kp-scores)))
           (if pair
               (cdr pair)
               (let ((new kp-score-counter))
                 (set! kp-score-counter (+ new 1))
                 (set! kp-scores (cons (cons score new) kp-scores))
                 new))))))

#(define (kp-first-score? ctx) (= (kp-score-id ctx) 0))

#(define (kp-staff-owner ctx)
   (let loop ((c ctx))
     (if (not c)
         #f
         (let ((name (ly:context-name c)))
           (if (memq name '(Staff DrumStaff))
               (let ((par (ly:context-parent c)))
                 (if (and par (memq (ly:context-name par) '(PianoStaff GrandStaff)))
                     par
                     c))
               (if (eq? name 'PianoStaff)
                   c
                   (loop (ly:context-parent c))))))))

#(define (kp-instrument-name ctx)
   (let loop ((c ctx))
     (if (not c)
         #f
         (let ((name (ly:context-property c 'instrumentName)))
           (if (and (string? name) (not (string=? name "")))
               name
               (loop (ly:context-parent c)))))))

#(define (kp-escape text)
   (let loop ((chars (string->list text)) (parts '()))
     (if (null? chars)
         (apply string-append (reverse parts))
         (let* ((ch (car chars))
                (code (char->integer ch)))
           (loop (cdr chars)
             (cons (if (and (>= code 32) (< code 127)
                            (not (char=? ch #\%)))
                       (string ch)
                       (string-append "%" (number->string code 16) ";"))
                   parts))))))

#(define (kp-staff ctx)
   (let ((display (kp-instrument-name ctx)))
     (if display
         (kp-escape display)
         (let* ((owner (kp-staff-owner ctx))
                (pair (and owner (assq owner kp-staff-ids))))
           (if pair
               (cdr pair)
               (let ((label (string-append "@staff" (number->string kp-staff-counter))))
                 (set! kp-staff-counter (+ kp-staff-counter 1))
                 (if owner (set! kp-staff-ids (cons (cons owner label) kp-staff-ids)))
                 label))))))

% "file<TAB>line<TAB>column" of an event's origin. The file matters: a voice
% defined in an \include must never be matched against the main file's text.
#(define (kp-location origin)
   (let ((loc (and (ly:input-location? origin)
                   (ly:input-file-line-char-column origin))))
     (if loc
         (ly:format "~a\t~a\t~a" (kp-escape (car loc)) (cadr loc) (caddr loc))
         "\t0\t0")))

#(define (kp-origin event)
   (kp-location (ly:event-property event 'origin)))

#(define (kp-note engraver event)
   (let* ((ctx (ly:translator-context engraver))
          (pitch (ly:event-property event 'pitch))
          (duration (ly:event-property event 'duration)))
     (when (kp-first-score? ctx)
       (kp-print "KN\t"
                 (kp-frac (ly:context-current-moment ctx)) "\t"
                 (kp-staff ctx) "\t"
                 (if (ly:pitch? pitch) (+ 60 (ly:pitch-semitones pitch)) 0) "\t"
                 (ly:duration->string duration) "\t"
                 (kp-frac (ly:duration->moment duration)) "\t"
                 (kp-origin event)))))

#(define (kp-rest engraver event)
   (let* ((ctx (ly:translator-context engraver))
          (duration (ly:event-property event 'duration)))
     (when (kp-first-score? ctx)
       (kp-print "KR\t"
                 (kp-frac (ly:context-current-moment ctx)) "\t"
                 (kp-staff ctx) "\t"
                 (ly:duration->string duration) "\t"
                 (kp-frac (ly:duration->moment duration)) "\t"
                 (kp-origin event)))))

#(define (kp-skip engraver event)
   (let* ((ctx (ly:translator-context engraver))
          (duration (ly:event-property event 'duration)))
     (when (kp-first-score? ctx)
       (kp-print "KSKIP\t"
                 (kp-frac (ly:context-current-moment ctx)) "\t"
                 (kp-staff ctx) "\t"
                 (ly:duration->string duration) "\t"
                 (kp-frac (ly:duration->moment duration)) "\t"
                 (kp-origin event)))))

#(define (kp-chord-note engraver event)
   (let* ((ctx (ly:translator-context engraver))
          (duration (ly:event-property event 'duration)))
     (when (kp-first-score? ctx)
       (kp-print "KCH\t"
                 (kp-frac (ly:context-current-moment ctx)) "\t"
                 (ly:duration->string duration) "\t"
                 (kp-frac (ly:duration->moment duration)) "\t"
                 (kp-origin event)))))

#(define (kp-chord-watch context)
   (make-engraver
     (listeners
       (note-event . kp-chord-note))))

#(define (kp-dynamic engraver event)
   (let* ((ctx (ly:translator-context engraver)))
     (when (kp-first-score? ctx)
       (kp-print "KD\t" (kp-frac (ly:context-current-moment ctx)) "\t"
                 (kp-staff ctx) "\t" (ly:event-property event 'text)))))

#(define (kp-articulation engraver event)
   (let* ((ctx (ly:translator-context engraver)))
     (when (kp-first-score? ctx)
       (kp-print "KA\t" (kp-frac (ly:context-current-moment ctx)) "\t"
                 (kp-staff ctx) "\t" (ly:event-property event 'articulation-type)))))

#(define (kp-text engraver event)
   (let* ((ctx (ly:translator-context engraver))
          (text (ly:event-property event 'text)))
     (when (kp-first-score? ctx)
       (kp-print "KX\t" (kp-frac (ly:context-current-moment ctx)) "\t"
                 (kp-staff ctx) "\t"
                 (if (markup? text) (markup->string text) text)))))

#(define (kp-span kind engraver event)
   (let* ((ctx (ly:translator-context engraver)))
     (when (kp-first-score? ctx)
       (kp-print kind "\t" (kp-frac (ly:context-current-moment ctx)) "\t"
                 (kp-staff ctx) "\t" (ly:event-property event 'span-direction)))))

#(define (kp-slur engraver event) (kp-span "KS" engraver event))
#(define (kp-tie engraver event) (kp-span "KT" engraver event))

#(define (kp-event-watch context)
   (make-engraver
     (listeners
       (note-event . kp-note)
       (rest-event . kp-rest)
       (multi-measure-rest-event . kp-rest)
       (skip-event . kp-skip)
       (dynamic-event . kp-dynamic)
       (articulation-event . kp-articulation)
       (text-script-event . kp-text)
       (slur-event . kp-slur)
       (tie-event . kp-tie))))

#(define (kp-bar-watch context)
   (let ((last #f))
     (make-engraver
       ((process-music engraver)
        (let* ((ctx (ly:translator-context engraver))
               (bar (ly:context-property ctx 'currentBarNumber))
               (ts (ly:context-property ctx 'timeSignature))
               (key (list bar ts)))
          (if (kp-first-score? ctx)
              (unless (equal? key last)
                (set! last key)
                (kp-print "KBAR\t"
                          (kp-frac (ly:context-current-moment ctx)) "\t"
                          bar "\t" (car ts) "\t" (cdr ts) "\t"
                          (kp-staff ctx)))
              (set! last key)))))))

#(define (kp-mark-callback engraver event)
   (let* ((ctx (ly:translator-context engraver))
          (origin (ly:event-property event 'origin))
          (loc (and origin (ly:input-file-line-char-column origin))))
     (when (kp-first-score? ctx)
       (kp-print "KMARK\t" (kp-frac (ly:context-current-moment ctx)) "\t"
                 (markup->string (ly:event-property event 'text)) "\t"
                 (if loc (cadr loc) 0)))))

#(define (kp-mark-watch context)
   (make-engraver (listeners (ad-hoc-mark-event . kp-mark-callback))))

% The staff of the voice a lyric line follows (\lyricsto / \addlyrics), or ""
% for a free-standing Lyrics context. This is LilyPond's own answer to "which
% part sings this syllable", so the core never has to guess it from text.
#(define (kp-lyric-staff ctx)
   (let ((voice (ly:context-property ctx 'associatedVoiceContext)))
     (if (ly:context? voice) (kp-staff voice) "")))

#(define (kp-lyric-text grob)
   (let ((text (ly:grob-property grob 'text)))
     (kp-escape (if (markup? text) (markup->string text) (format #f "~a" text)))))

#(define (kp-lyric-ack engraver grob source-engraver)
   (let* ((ctx (ly:translator-context engraver))
          (cause (ly:grob-property grob 'cause)))
     (when (kp-first-score? ctx)
       (kp-print "LSYL\t" (kp-lyric-text grob) "\t"
                 (kp-frac (ly:context-current-moment ctx)) "\t"
                 (kp-location (and (ly:stream-event? cause)
                                   (ly:event-property cause 'origin)))
                 "\t" (kp-lyric-staff ctx)))))

#(define (kp-lyric-watch context)
   (make-engraver
     (acknowledgers
       ((lyric-syllable-interface engraver grob source-engraver)
        (kp-lyric-ack engraver grob source-engraver)))))

% Called after the user's score: the length of every music variable the score
% defined (LilyPond's built-in shortcuts are skipped), then every source file
% LilyPond read, so callers can key caches on the complete input.
#(define (kp-print-lengths)
   (module-for-each
    (lambda (sym var)
      (let ((value (variable-ref var)))
        (when (and (ly:music? value)
                   (not (eq? value (hash-ref kp-builtin-music sym #f))))
          (kp-print "KLEN\t" sym "\t" (kp-frac (ly:music-length value))))))
    (current-module))
   (for-each (lambda (file) (kp-print "KSRC\t" (kp-escape file)))
             (ly:source-files)))

\layout {
  \context {
    \Staff
    \consists #kp-bar-watch
  }
  \context {
    \Voice
    \consists #kp-event-watch
    \consists #kp-mark-watch
  }
  \context {
    \DrumVoice
    \consists #kp-event-watch
    \consists #kp-mark-watch
  }
  \context {
    \Dynamics
    \consists #kp-event-watch
  }
  \context {
    \ChordNames
    \consists #kp-chord-watch
  }
  \context {
    \Lyrics
    \consists #kp-lyric-watch
  }
}
