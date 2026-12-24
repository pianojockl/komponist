\version "2.26.0"

\header {
  title = "Transposing fixture"
  tagline = ""
}

global = {
  \key c \major
  \time 4/4
}

clarinetVoice = \relative c'' {
  \global
  \transposition bes
  c4 d e f |
  g a b c |
}

clarinetPart = \new Staff \with {
  instrumentName = "Clarinet"
} { \clef treble \clarinetVoice }

hornVoice = \relative c' {
  \global
  \transposition f
  c4 d e f |
  g a b c |
}

hornPart = \new Staff \with {
  instrumentName = "Horn"
} { \clef treble \hornVoice }

shiftedVoice = \transpose bes c {
  \relative c' {
    \global
    c4 d e f |
    g a b c |
  }
}

shiftedPart = \new Staff \with {
  instrumentName = "Shifted"
} { \clef treble \shiftedVoice }

\score {
  <<
    \clarinetPart
    \hornPart
    \shiftedPart
  >>
  \layout { }
}
