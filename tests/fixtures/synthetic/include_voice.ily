\version "2.26.0"

global = {
  \key c \major
  \time 4/4
}

betaVoice = \relative c {
  \clef bass
  \global
  c4 d e f |
  g2 a |
}

betaLyrics = \lyricmode {
  one two three four five six
}
