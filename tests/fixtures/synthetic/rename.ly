\version "2.26.0"

\header {
  title = "Rename fixture"
  tagline = ""
}

global = {
  \key c \major
  \time 4/4
}

oldVoice = \relative c' {
  \global
  c4 d e f |
  g1 |
}

oldLyrics = \lyricmode {
  one two three four five
}

oldPart = <<
  \new Staff \with {
    instrumentName = "Old"
    shortInstrumentName = "O"
    \consists "Ambitus_engraver"
  } { \oldVoice }
  \addlyrics { \oldLyrics }
>>

\score {
  <<
    \oldPart
  >>
  \layout { }
}
