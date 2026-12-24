\version "2.26.0"

\paper {
  ragged-right = ##t
}

\midi { }

#(define (helper x) x)

\frobnicate

voice = {
  c'4 d e f
}

\score {
  \new Staff { \voice }
  \layout { }
}
