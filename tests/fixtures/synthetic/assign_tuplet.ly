\version "2.26.0"

\header {
  title = "Assign tuplet fixture"
  tagline = ""
}

global = {
  \key c \major
  \time 4/4
}

sourceVoice = \relative c' {
  \global
  c4 d e f |
  \tuplet 3/2 {
    g8 a b c d e
    f8 g a b c d
    e8 f g a b c
    d8 e f g a b
  } |
  e4 f g a |
}

targetVoice = \relative c' {
  \global
  r1 |
  r1 |
  r1 |
  r1 |
}

sourceLyrics = \lyricmode { }

targetLyrics = \lyricmode { }

sourcePart = <<
  \new Staff \with { instrumentName = "Source" } { \sourceVoice }
>>

targetPart = <<
  \new Staff \with { instrumentName = "Target" } { \targetVoice }
>>

\score {
  <<
    \sourcePart
    \targetPart
  >>
  \layout { }
}
