(small job: 40 x 30 mm outline with one rounded corner, 1 mm deep)
G21 G90 G17
G0 Z5
G0 X0 Y0
M3 S1001 (spindle on)
G1 Z-1 F200
G1 X40 F300
G1 Y20
G3 X30 Y30 I-10 J0
G1 X0
G1 Y0
G0 Z5
M5 (spindle off)
M30
