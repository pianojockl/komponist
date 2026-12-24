\version "2.26.0"

\header {
  title = "Assign comment fixture"
  tagline = ""
}

global = {
  \key c \major
  \time 4/4
}

sourceVoice = \relative c' {
  \global
  c4 d e f |
  g1 |
  a1 |
  % Section marker
  b1 |
}

targetVoice = \relative c' {
  \global
  r1 |
  % Silent section
  r1 |
  % Another silent bar
  r1 |
  r1 |
}

sourceLyrics = \lyricmode {
  one two three four five six seven
}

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
