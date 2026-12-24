% Komponist probe — included *before* the user's score.
%
% 1. LilyPond's stock event-listener.ly writes one <output>-<instrument>.notes
%    file per staff with absolute time (in whole notes), pitch, duration and
%    point-and-click source line/column.
% 2. The tiny engraver below prints bar/time-signature changes on stdout.
%
% Nothing here changes the engraved output.

\include "event-listener.ly"

#(define (kp-print . xs)
   (for-each display xs)
   (newline))

#(define (kp-moment->float m)
   (exact->inexact (/ (ly:moment-main m) 1)))

#(define (kp-print-lengths)
   (module-for-each
    (lambda (sym var)
      (let ((v (variable-ref var)))
        (when (ly:music? v)
          (kp-print "KLEN\t" sym "\t" (kp-moment->float (ly:music-length v))))))
    (current-module)))

#(define (kp-bar-watch context)
   (let ((last #f))
     (make-engraver
       ((process-music engraver)
        (let* ((ctx  (ly:translator-context engraver))
               (bar  (ly:context-property ctx 'currentBarNumber))
               (ts   (ly:context-property ctx 'timeSignature))
               (inst (ly:context-property ctx 'instrumentName))
               (key  (list bar ts)))
          (unless (equal? key last)
            (set! last key)
            (kp-print "KBAR\t"
                      (exact->inexact
                       (/ (ly:moment-main (ly:context-current-moment ctx)) 1))
                      "\t" bar
                      "\t" (car ts) "\t" (cdr ts)
                      "\t" (if (string? inst) inst "-"))))))))

#(define (kp-mark-callback engraver event)
   (let* ((ctx (ly:translator-context engraver))
          (origin (ly:event-property event 'origin))
          (loc (and origin (ly:input-file-line-char-column origin))))
     (kp-print "KMARK\t"
               (exact->inexact (/ (ly:moment-main (ly:context-current-moment ctx)) 1))
               "\t" (markup->string (ly:event-property event 'text))
               "\t" (if loc (cadr loc) 0))))

#(define (kp-mark-watch context)
   (make-engraver
     (listeners
       (ad-hoc-mark-event . kp-mark-callback))))

#(define (kp-lyric-ack engraver grob source-engraver)
   (let* ((ctx (ly:translator-context engraver))
          (cause (ly:grob-property grob 'cause))
          (loc (and cause (ly:event-property cause 'origin)))
          (orig (and loc (ly:input-file-line-char-column loc))))
     (kp-print "LSYL\t" (ly:grob-property grob 'text)
               "\t" (exact->inexact
                      (/ (ly:moment-main (ly:context-current-moment ctx)) 1))
               "\t" (if orig (cadr orig) 0)
               "\t" (if orig (caddr orig) 0)
               "\t" (if orig (cadddr orig) 0))))

#(define (kp-lyric-watch context)
   (make-engraver
     (acknowledgers
       ((lyric-syllable-interface engraver grob source-engraver)
        (kp-lyric-ack engraver grob source-engraver)))))

\layout {
  \context {
    \Staff
    \consists #kp-bar-watch
  }
  \context {
    \Voice
    \consists #kp-mark-watch
  }
  \context {
    \Lyrics
    \consists #kp-lyric-watch
  }
}
