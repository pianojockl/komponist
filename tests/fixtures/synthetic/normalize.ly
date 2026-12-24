\version "2.26.0"

\header {
  title = "Normalize fixture"
  tagline = ""
}

global = {
  \key c \major
  \time 4/4
}

% Short row: ends after bar 2; every normalization pads it.
alphaVoice = \relative c'' {
  \global
  c4 d e f |
  g4 a b c |
}

alphaLyrics = \lyricmode {
  one two three four five six se ven eight
}

% Long safe row: notes to bar 6, then a rest-only bar 7 to clip.
bertaVoice = \relative c' {
  \global
  e4 f g a |
  b4 c d e |
  \time 3/4
  c4 d e |
  d4 e f |
  e4 f g |
  f4 g a |
  R2. |
}

bertaLyrics = \lyricmode {
  La la la la la la la la
  la la la la la
}

% Long destructive row: notes in bar 7, the bar a clip to 6 removes.
carlaVoice = \relative c {
  \global
  c4 d e f |
  d4 e f g |
  \time 3/4
  e4 f g |
  f4 g a |
  g4 a b |
  a4 b c |
  b4 c d |
}

carlaLyrics = \lyricmode {
  Tra ra tra ra ra tra tra ra
  tra tra ra ra tra ra ra tra
  tra ra ra ra tra ra ra
}

% Late row: rests before bar 6; shift moves the entrance.
doraVoice = \relative c'' {
  \global
  R1 |
  R1 |
  \time 3/4
  R2. |
  R2. |
  R2. |
  a4 b c |
}

doraLyrics = \lyricmode {
  Spät
}

% Reserved, still-empty staff: normalization gives it the right rests.
evaVoice = {
  \global
}

evaPart = <<
  \new Staff \with { instrumentName = "Eva" } { \clef treble \evaVoice }
>>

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
  \addlyrics { \carlaLyrics }
>>

doraPart = <<
  \new Staff \with { instrumentName = "Dora" } { \clef treble \doraVoice }
  \addlyrics { \doraLyrics }
>>

\score {
  <<
    \alphaPart
    \bertaPart
    \carlaPart
    \doraPart
    \evaPart
  >>
  \layout { }
}
