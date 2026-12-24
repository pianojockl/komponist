\version "2.26.0"

\header {
  title = "Shift fixture"
  tagline = ""
}

global = {
  \key c \major
  \time 4/4
}

alphaVoice = \relative c'' {
  \global
  c4 d e f |
  g4 a b c |
}

alphaLyrics = \lyricmode {
  one two three four five six seven eight
}

betaVoice = \relative c' {
  \global
  R1 |
  R1 |
  e4 f g a |
  c1 |
}

betaLyrics = \lyricmode {
  nine ten eleven twelve five
}

alphaPart = <<
  \new Staff \with { instrumentName = "Alpha" } { \clef treble \alphaVoice }
  \addlyrics { \alphaLyrics }
>>

betaPart = <<
  \new Staff \with { instrumentName = "Beta" } { \clef treble \betaVoice }
  \addlyrics { \betaLyrics }
>>

\score {
  <<
    \alphaPart
    \betaPart
  >>
  \layout { }
}
