\version "2.26.0"

\header {
  title = "Export trio fixture"
  tagline = ""
}

global = {
  \key c \major
  \time 4/4
}

alphaVoice = \relative c'' {
  \global
  g1 |
  g4 a b c |
}

alphaLyrics = \lyricmode {
  one two three four five
}

bertaVoice = \relative c' {
  \global
  R1 |
  e4 f g a |
}

bertaLyrics = \lyricmode {
  La la la la
}

carlaVoice = \relative c {
  \global
  R1 |
  c4 d e f |
}

alphaPart = <<
  \new Staff \with { instrumentName = "Alpha" } { \clef treble \alphaVoice }
  \addlyrics { \alphaLyrics }
>>

bertaPart = <<
  \new Staff \with { instrumentName = "Berta" } { \clef treble \bertaVoice }
  \addlyrics { \bertaLyrics }
>>

carlaPart = <<
  \new Staff \with { instrumentName = "Carla" } { \clef bass \carlaVoice }
>>

\score {
  <<
    \alphaPart
    \bertaPart
    \carlaPart
  >>
  \layout { }
}
