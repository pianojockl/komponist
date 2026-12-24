\version "2.26.0"

\header {
  title = "Quoted lyrics fixture"
  tagline = ""
}

global = {
  \key c \major
  \time 4/4
}

singerVoice = \relative c' {
  \global
  c4 d e f |
}

singerLyrics = \lyricmode {
  "Hello world!" la la la
}

singerPart = \new Staff \with { instrumentName = "Singer" } {
  \singerVoice
}
\addlyrics { \singerLyrics }

\score {
  <<
    \singerPart
  >>
  \layout { }
}
