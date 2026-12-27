(tool change with M6, which stock Grbl refuses with error:20)
G21 G90 G54
G0 Z5
G0 X0 Y0
G1 X10 F400
M5
M6 T2
M3 S1000
G1 Y10 F400
M5
M30
