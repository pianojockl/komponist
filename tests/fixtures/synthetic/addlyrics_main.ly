\version "2.26.0"

\header {
  title = "Trailing lyrics fixture"
  tagline = ""
}

global = {
  \key c \major
  \time 3/4
}

alphaVoice = \relative c'' {
  \global
  R2. * 2
  c4 d e | f2 g4 |
}

alphaLyrics = \lyricmode {
  one two three four five
}

betaVoice = \relative c {
  \global
  \clef bass
  R2. * 3
  g4 a b | c2. |
}

betaLyrics = \lyricmode {
  seven eight nine ten
}

alphaPart = \new Staff \with {
  instrumentName = "Alpha"
} { \alphaVoice }
\addlyrics { \alphaLyrics }

betaPart = \new Staff \with {
  instrumentName = "Beta"
} { \clef bass \betaVoice }
\addlyrics { \betaLyrics }

\score {
  <<
    \alphaPart
    \betaPart
  >>
  \layout { }
}
