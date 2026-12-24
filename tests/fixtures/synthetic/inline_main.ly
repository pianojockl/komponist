\version "2.26.0"

\header {
  title = "Inline parts fixture"
  tagline = ""
}

global = {
  \key c \major
  \time 4/4
}

alphaVoice = \relative c'' {
  \global
  c4 d e f |
  g2 a |
}

alphaLyrics = \lyricmode {
  one two three four five
}

tacetVoice = \relative c {
  \global
  R1 |
  R1 |
  R1 |
  R1 |
}

pianoRight = \relative c' {
  \global
  <c e g>2 <d f a> |
  <e g b>1 |
  r1 |
  r1 |
}

pianoLeft = \relative c {
  \global
  c2 g |
  c1 |
  r1 |
  r1 |
}

\score {
  <<
    \new Staff \with { instrumentName = "Alpha" } { \alphaVoice }
    \addlyrics { \alphaLyrics }
    \new Staff { \tacetVoice }
    \new PianoStaff \with { instrumentName = "Piano" } <<
      \new Staff = "right" { \pianoRight }
      \new Staff = "left" { \clef bass \pianoLeft }
    >>
  >>
  \layout { }
}
