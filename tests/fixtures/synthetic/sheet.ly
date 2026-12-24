\version "2.26.0"

\header {
  title = "Sheet fixture"
  tagline = ""
}

global = {
  \key c \major
  \time 4/4
}

structure = {
  \mark \markup \rounded-box "A"
  s1 * 4
}

chordNames = \chordmode {
  \global
  c1 g a:m f
}

alphaVoice = \relative c'' {
  \global
  c4 d e f | g a b c | R1 | c1
}

alphaLyrics = \lyricmode {
  one two three four five six seven eight
}

betaVoice = \relative c' {
  \global
  R1 | R1 | e4 f g a | c1
}

betaLyrics = \lyricmode {
  nine ten eleven twelve
}

violinVoice = \relative c'' {
  \global
  c4 d e f | g a b c | e f g a | c1
}

right = \relative c'' {
  \global
  <c e g>2 <d f a> | <e g b>1 | <f a c>2 <g b d> | <a c e>1
}

left = \relative c {
  \global
  c2 g | c1 | f2 c | f1
}

leadSheetPart = <<
  \new ChordNames \chordNames
  \new Staff \with { instrumentName = "Lead" } << \structure \alphaVoice >>
  \addlyrics { \alphaLyrics }
>>

alphaPart = <<
  \new Staff \with { instrumentName = "Alpha" } << \structure \alphaVoice >>
  \addlyrics { \alphaLyrics }
>>

betaPart = <<
  \new Staff \with { instrumentName = "Beta" } << \structure \betaVoice >>
  \addlyrics { \betaLyrics }
>>

pianoPart = \new PianoStaff \with { instrumentName = "Piano" } <<
  \new Staff = "right" \right
  \new Staff = "left" { \clef bass \left }
>>

violinPart = \new Staff \with { instrumentName = "Violin" } <<
  \structure \violinVoice
>>

\score {
  <<
    \leadSheetPart
    \alphaPart
    \betaPart
    \pianoPart
    \violinPart
  >>
  \layout { }
}
