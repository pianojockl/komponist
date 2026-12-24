\version "2.26.0"

\header {
  title = "Export fixture"
  tagline = ""
}

global = {
  \key c \major
  \time 4/4
}

alphaVoice = \relative c' {
  \global
  c4 d e f |
  g2 a |
  b4 c d e |
  \time 3/4
  R2. |
  R2. |
  R2. |
}

alphaLyrics = \lyricmode {
  one two three four five six se ven eight nine
}

betaVoice = \relative c {
  \global
  R1 |
  R1 |
  g4 r2. |
  \time 3/4
  d2 e4 |
  f2 g4 |
  a2. |
}

betaLyrics = \lyricmode {
  Herr wie lang o Herr er hö re
}

pianoRight = \relative c' {
  \global
  \tempo "Andante" 4 = 80
  \mark \markup \rounded-box "A"
  <c e g>2 <d f a> |
  <e g b>1 |
  <f a c>2 \mark \markup \rounded-box "B" <g b d> |
  \key d \major
  \time 3/4
  <a cis e>2. |
  <b d fis>2. |
  <a d fis>2. |
}

pianoLeft = \relative c {
  \global
  c2 g |
  c1 |
  f2 g |
  \time 3/4
  d'2. |
  g,2. |
  d'2. |
}

alphaPart = <<
  \new Staff \with { instrumentName = "Alpha" } { \clef treble \alphaVoice }
  \addlyrics { \alphaLyrics }
>>

betaPart = <<
  \new Staff \with { instrumentName = "Beta" } { \clef bass \betaVoice }
  \addlyrics { \betaLyrics }
>>

pianoPart = \new PianoStaff \with { instrumentName = "Piano" } <<
  \new Staff = "right" { \pianoRight }
  \new Staff = "left" { \pianoLeft }
>>

\score {
  <<
    \alphaPart
    \betaPart
    \pianoPart
  >>
  \layout { }
}
