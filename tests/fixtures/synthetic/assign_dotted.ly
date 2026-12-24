\version "2.26.0"

\header {
  title = "Assign dotted fixture"
  tagline = ""
}

global = {
  \key c \major
  \time 4/4
}

sourceVoice = \relative c' {
  \global
  c8 d e f g a b c |
  d8 e f g a b c d |
}

targetVoice = \relative c' {
  \global
  r4 r4. |
  r1 |
}

sourceLyrics = \lyricmode { }

targetLyrics = \lyricmode { }

sourcePart = <<
  \new Staff \with { instrumentName = "Source" } { \sourceVoice }
  \addlyrics { \sourceLyrics }
>>

targetPart = <<
  \new Staff \with { instrumentName = "Target" } { \targetVoice }
  \addlyrics { \targetLyrics }
>>

\score {
  <<
    \sourcePart
    \targetPart
  >>
  \layout { }
}
