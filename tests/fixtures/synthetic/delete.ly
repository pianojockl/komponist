\version "2.26.0"

\header {
  title = "Delete fixture"
  tagline = ""
}

global = {
  \key c \major
  \time 4/4
}

structure = {
  \mark \markup \rounded-box "A"
  s1 |
  s1 |
  \mark \markup \rounded-box "B"
  s1 |
  \mark \markup \rounded-box "C"
  s1 |
  s1 |
}

alphaVoice = \relative c'' {
  \global
  c4 d e f |
  g a b c |
  d e f g |
  a b c d |
  c1 |
}

alphaLyrics = \lyricmode {
  one two three four five six seven eight
  nine ten eleven twelve thirteen fourteen
  fifteen sixteen seventeen
}

betaVoice = \relative c' {
  \global
  R1 * 5
}

alphaPart = <<
  \new Staff \with { instrumentName = "Alpha" } << \structure \alphaVoice >>
  \addlyrics { \alphaLyrics }
>>

betaPart = <<
  \new Staff \with { instrumentName = "Beta" } { \clef bass \betaVoice }
>>

\score {
  <<
    \alphaPart
    \betaPart
  >>
  \layout { }
}
