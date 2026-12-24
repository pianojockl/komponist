\version "2.26.0"

\include "include_defs.ily"

\header {
  title = "Included definitions fixture"
  tagline = ""
}

betaVoice = \relative c {
  \clef bass
  \global
  R1 |
  g4 a b c |
}

betaLyrics = \lyricmode {
  seven eight nine ten
}

alphaPart = <<
  \new Staff \with { instrumentName = "Alpha" } { \clef treble \alphaVoice }
  \addlyrics { \alphaLyrics }
>>

betaPart = <<
  \new Staff \with { instrumentName = "Beta" } { \betaVoice }
  \addlyrics { \betaLyrics }
>>

pianoPart = \new PianoStaff \with { instrumentName = "Piano" } <<
  \new Staff = "right" { \pianoRight }
  \new Staff = "left" { \clef bass \pianoLeft }
>>

\score {
  <<
    \alphaPart
    \betaPart
    \pianoPart
  >>
  \layout { }
}
