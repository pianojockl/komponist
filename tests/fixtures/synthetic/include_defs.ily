\version "2.26.0"

global = {
  \key c \major
  \time 4/4
}

alphaVoice = \relative c'' {
  c4 d e f |
  g2 a |
}

alphaLyrics = \lyricmode {
  one two three four five six
}

pianoRight = \relative c' {
  <c e g>2 <d f a> |
  <e g b>1 |
}

pianoLeft = \relative c {
  c2 g |
  c1 |
}
