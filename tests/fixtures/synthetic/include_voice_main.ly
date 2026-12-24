\version "2.26.0"

\include "include_voice.ily"

\header {
  title = "Included voice fixture"
  tagline = ""
}

betaPart = <<
  \new Staff \with { instrumentName = "Beta" } { \betaVoice }
  \addlyrics { \betaLyrics }
>>

\score {
  <<
    \betaPart
  >>
  \layout { }
}
