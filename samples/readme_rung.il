[SYMBOLS]
X10    pump start
X11    tank low level
M9037  always OFF
Y30    transfer pump
D20    flow, 0.1 m3/h
D21    minutes
D22    volume, low word

[PROGRAM]
0     LD    X10
1     ANI   X11
2     AND   M9037
3     OUT   Y30
; accumulate volume
4     LD    Y30
5     *P    D20 D21 D22
9     END
