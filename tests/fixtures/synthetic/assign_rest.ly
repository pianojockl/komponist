\version "2.26.0"

\header {
  title = "Assign rest fixture"
  tagline = ""
}

global = {
  \key c \major
  \time 4/4
}

sourceVoice = \relative c' {
  \global
  c4 d e8 f8 |
  g a b c d e f g |
  a b c d e f g a |
}

targetVoice = \relative c' {
  \global
  R1 * 4 |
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
