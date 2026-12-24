\version "2.26.0"
\header { title = "Polymetric" }

\layout {
  \context { \Score \remove "Timing_translator" }
  \context { \Staff \consists "Timing_translator" }
}

\score {
  <<
    \new Staff \with { instrumentName = "Triple" } \relative c'' {
      \time 3/4 c2 d4 | e2 f4 | g2 a4 | b2 c4
    }
    \new Staff \with { instrumentName = "Duple" } \relative c' {
      \time 4/4 c1 | d1 | e1
    }
  >>
  \layout { }
}
