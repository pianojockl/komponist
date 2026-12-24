\version "2.26.0"

\header {
  title = "Ragged fixture"
  tagline = ""
}

global = {
  \key c \major
  \time 4/4
}

aVoice = \relative c' {
  \global
  c1 |
  d1 |
}

bVoice = \relative c' {
  \global
  e1 |
  f1 |
  g1 |
}

aPart = \new Staff \with { instrumentName = "A" } { \aVoice }
bPart = \new Staff \with { instrumentName = "B" } { \bVoice }

\score {
  <<
    \aPart
    \bPart
  >>
  \layout { }
}
