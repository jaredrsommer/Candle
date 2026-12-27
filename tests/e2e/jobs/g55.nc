(uses the second work coordinate system, G55)
G21 G90 G55
G0 Z5
G0 X0 Y0
M3 S1001 (spindle on)
G1 Z-1 F200
G1 X10 F400
G1 Y10
G0 Z5
M5 (spindle off)
M30
