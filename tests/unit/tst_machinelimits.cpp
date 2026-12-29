// This file is a part of "Candle" application.

#include <QtTest>
#include <QRandomGenerator>
#include "parser/gcodepreprocessorutils.h"

#include "parser/gcodeviewparse.h"
#include "shopview/machinelimits.h"

namespace {

// Work zero 20 mm from the X and Y ends, and 20 mm below the top, on a table of 284 x 180 x 40
const QVector3D OFFSET(-264, -160, -20);

void parse(GcodeViewParse &view, const QString &program, double arcPrecision = 5)
{
    GcodeParser parser;
    foreach (const QString &line, program.split('\n')) parser.addCommand(line);
    view.reset();
    view.updateFromParser(&parser, arcPrecision, true);
}

MachineLimits table()
{
    const bool plus[3] = { true, true, true };
    MachineLimits limits;
    limits.setTravel(QVector3D(284, 180, 40));
    limits.learnDirections(QVector3D(-1, -1, -1), plus);
    return limits;
}

FitResult check(GcodeViewParse &view, const QVector3D &offset = OFFSET, const MachineLimits &limits = table())
{
    return checkFit(*view.getLineSegments(), view.arcExtremes(), offset, limits);
}

QString text(const QString &program)
{
    GcodeViewParse view;
    parse(view, program);
    return fitText(check(view), table());
}

QList<int> reds(GcodeViewParse &view)
{
    QList<int> list;
    for (int i = 0; i < view.getLineSegments()->count(); i++)
        if (view.getLineSegments()->at(i).isOutside()) list << i;
    return list;
}

}

// Of the reader in linesChangedAtRandom()
enum Reader { NotRead, NotFollowed, Followed };

class TestMachineLimits : public QObject
{
    Q_OBJECT

    static MachineLimits homed(const QVector3D &home, bool x = false, bool y = false, bool z = false)
    {
        MachineLimits limits;
        const bool plus[3] = { x, y, z };
        limits.setTravel(QVector3D(284, 180, 40));
        limits.learnDirections(home, plus);
        return limits;
    }

private slots:
    void travelBelowZero()
    {
        const MachineLimits l = homed(QVector3D(-1, -1, -1));
        QVERIFY(l.ready());
        QCOMPARE(l.min(), QVector3D(-284, -180, -40));
        QCOMPARE(l.max(), QVector3D(0, 0, 0));
    }

    void travelAboveZeroInXAndY()
    {
        // the setting counts only for a position of 0
        const MachineLimits l = homed(QVector3D(1, 1, -1), true, true, false);
        QCOMPARE(l.min(), QVector3D(0, 0, -40));
        QCOMPARE(l.max(), QVector3D(284, 180, 0));
    }

    void homeAtZeroUsesTheReferenceSetting()
    {
        const MachineLimits l = homed(QVector3D(0, 0, -0.0f), true, false, true);
        QCOMPARE(l.min(), QVector3D(-284, 0, -40));
        QCOMPARE(l.max(), QVector3D(0, 180, 0));
    }

    void missingTravelIsUnknown()
    {
        const bool plus[3] = { true, true, true };
        MachineLimits l;
        QVERIFY(!l.sizeKnown());
        l.setTravel(QVector3D(284, 0, 40));
        l.learnDirections(QVector3D(-1, -1, -1), plus);
        QVERIFY(!l.sizeKnown());
        QVERIFY(!l.ready());
        QCOMPARE(l.jogDistance(0, +1, -10, 50), 50.0);
        l.setTravel(QVector3D(284, -5, 40));
        QVERIFY(!l.sizeKnown());
        // the size may come after homing
        l.setTravel(QVector3D(284, 180, 40));
        QVERIFY(l.ready());
        QCOMPARE(l.min().y(), -180.0f);
    }

    void onlyWhileHomed()
    {
        MachineLimits l;
        l.setTravel(QVector3D(284, 180, 40));
        QVERIFY(l.sizeKnown());
        QVERIFY(!l.ready());
        l = homed(QVector3D(-1, -1, -1));
        l.clearHomed();
        QVERIFY(l.sizeKnown());
        QVERIFY(!l.ready());
        QCOMPARE(l.jogDistance(0, +1, -10, 50), 50.0);
        QCOMPARE(l.jogDistance(QVector3D(1, 0, 0), QVector3D(-10, 0, 0), 50), 50.0);
    }

    void jogKeepsOneMillimetreClear()
    {
        const MachineLimits l = homed(QVector3D(-1, -1, -1));
        QCOMPARE(l.jogDistance(0, +1, -10, 50), 9.0);
        QCOMPARE(l.jogDistance(0, +1, -10, 5), 5.0);
        QCOMPARE(l.jogDistance(0, -1, -280, 50), 3.0);
        QCOMPARE(l.jogDistance(2, -1, -10, 100), 29.0);
    }

    void jogAtTheEdgeIsNeverNegative()
    {
        const MachineLimits l = homed(QVector3D(-1, -1, -1));
        QCOMPARE(l.jogDistance(0, +1, -1, 50), 0.0);
        QCOMPARE(l.jogDistance(0, +1, -0.5, 50), 0.0);
        QCOMPARE(l.jogDistance(0, +1, 3, 50), 0.0);
        QCOMPARE(l.jogDistance(0, -1, -283.5, 50), 0.0);
        QCOMPARE(l.jogDistance(0, -1, -0.5, 50), 50.0);
    }

    void jogAlongTwoAxesKeepsItsDirection()
    {
        // the axis with the least room decides
        const MachineLimits l = homed(QVector3D(-1, -1, -1));
        const QVector3D at(-10, -20, -1);
        QCOMPARE(l.jogDistance(QVector3D(1, 1, 0), at, 50), 9.0);
        QCOMPARE(l.jogDistance(QVector3D(-1, 1, 0), at, 50), 19.0);
        QCOMPARE(l.jogDistance(QVector3D(1, 0, 1), at, 50), 0.0);
        QCOMPARE(l.jogDistance(QVector3D(-1, -1, 0), at, 5), 5.0);
    }

    // --- Fit -------------------------------------------------------------------------

    void fitsWithTheSmallestSpare()
    {
        GcodeViewParse p;
        parse(p, "G21 G90\nG0 X10 Y10 Z5\nG1 X241.5 F500\nY100\n");
        const FitResult r = check(p);
        QVERIFY(r.checked && r.fits && !r.outside);
        QCOMPARE(fitText(r, table()), QString("Fits, 22.5 mm spare at X+"));
        QCOMPARE(reds(p), QList<int>());
    }

    void namesTheMinusSide()
    {
        QCOMPARE(text("G21 G90\nG0 X3 Y10 Z5\nX50\n"), QString("Fits, 23 mm spare at X\u2212"));
        QCOMPARE(text("G21 G90\nG0 X-30 Y10 Z5\nX50\n"), QString("Goes 10 mm past X\u2212"));
        QCOMPARE(text("G21 G90\nG0 X30 Y-20.04 Z5\nX50\n"), QString("Goes 0.1 mm past Y\u2212"));
    }

    void goesPastTheEnd()
    {
        GcodeViewParse p;
        parse(p, "G21 G90\nG0 X10 Y10 Z5\nG1 X276.5 F500\nX20\nX30\n");
        const FitResult r = check(p);
        QVERIFY(r.checked && !r.fits && r.outside);
        QCOMPARE(fitText(r, table()), QString("Goes 12.5 mm past X+"));
        // there and back, but nothing else
        QCOMPARE(reds(p), QList<int>({ 1, 2 }));
    }

    void theWorstAxisCounts()
    {
        QCOMPARE(text("G21 G90\nG0 X270 Y10 Z5\nY190\nZ-30\n"), QString("Goes 30 mm past Y+"));
    }

    void zCountsOnlyIfItGoesTooFar()
    {
        GcodeViewParse p;
        // 1 mm of 40 is left below, 0 above
        parse(p, "G21 G90\nG0 X100 Y80 Z20\nG1 Z-19 F100\nX110\n");
        FitResult r = check(p);
        QCOMPARE(fitText(r, table()), QString("Fits, 80 mm spare at Y+"));

        parse(p, "G21 G90\nG0 X100 Y80 Z20\nG1 Z-23 F100\nX110\n");
        r = check(p);
        QCOMPARE(fitText(r, table()), QString("Goes 3 mm past Z\u2212"));
        // it colors nothing
        QVERIFY(!r.fits && !r.outside);
        QCOMPARE(reds(p), QList<int>());

        QCOMPARE(text("G21 G90\nG0 X100 Y80 Z20.5\n"), QString("Goes 0.5 mm past Z+"));
    }

    void rapidsCount()
    {
        QCOMPARE(text("G21 G90\nG0 X10 Y10 Z5\nG0 X274\nG0 X10\nG1 X20 F100\n"), QString("Goes 10 mm past X+"));
    }

    void exactlyOnTheEdgeFits()
    {
        QCOMPARE(text("G21 G90\nG0 X10 Y10 Z5\nX264\n"), QString("Fits, 0 mm spare at X+"));
        QCOMPARE(text("G21 G90\nG0 X10 Y10 Z5\nX264.004\n"), QString("Fits, 0 mm spare at X+"));
        QCOMPARE(text("G21 G90\nG0 X10 Y10 Z5\nX264.006\n"), QString("Goes 0.1 mm past X+"));
    }

    void spareIsNeverRoundedUp()
    {
        QCOMPARE(text("G21 G90\nG0 X10 Y10 Z5\nX263.01\n"), QString("Fits, 0.9 mm spare at X+"));
    }

    void axesThatNeverMoveAreLeftOut()
    {
        QCOMPARE(text("G21 G90\nG0 X20\nX30\n"), QString("Fits, 40 mm spare at X\u2212"));
        QCOMPARE(text("G21 G90\nG0 Z5\n"), QString("Fits"));
        QCOMPARE(text("G21 G90\nG0 Z-25\n"), QString("Goes 5 mm past Z\u2212"));
    }

    void theStartOfTheFirstMoveIsIgnored()
    {
        // even if a place is written there
        QVector<LineSegment> segments;
        LineSegment s(QVector3D(-500, 0, 0), QVector3D(50, 60, 0), 0);
        s.setModelStart(s.getStart());
        s.setModelEnd(s.getEnd());
        segments << s;
        const FitResult r = checkFit(segments, {}, OFFSET, table());
        QVERIFY(r.fits);
        QVERIFY(!segments[0].isOutside());
    }

    void machineCoordinates_data()
    {
        QTest::addColumn<QString>("lines");
        QTest::addColumn<QString>("expected");
        // Travel is -284..0, -180..0 and -40..0, work zero -264, -160, -20

        // G53 names a place of the machine, whatever the parser makes of it
        QTest::newRow("top of Z") << "G53 G0 Z0\nX30" << "Fits, 30 mm spare at X\u2212";
        QTest::newRow("above Z") << "G53 G0 Z35\nX30" << "Goes 35 mm past Z+";
        QTest::newRow("in reach") << "G53 G0 X-200 Y-100\nX30 Y50" << "Fits, 30 mm spare at X\u2212";
        QTest::newRow("near the end") << "G53 G0 X-3.5\nX30" << "Fits, 3.5 mm spare at X+";
        QTest::newRow("out of reach") << "G53 G0 X900\nX30" << "Goes 900 mm past X+";
        QTest::newRow("alone in its line") << "G53 X-290\nX30" << "Goes 6 mm past X\u2212";
        QTest::newRow("absolute after G91") << "G91\nG53 G0 X-290\nG90\nX30" << "Goes 6 mm past X\u2212";
        QTest::newRow("inches") << "G20\nG53 G0 X-12\nG21 X30" << "Goes 20.8 mm past X\u2212";
        // The same number again is a place in work coordinates
        QTest::newRow("then work Z") << "G53 G0 Z-30\nZ-30" << "Goes 10 mm past Z\u2212";
        QTest::newRow("then work X") << "G53 G0 X-60\nG0 X-60" << "Goes 40 mm past X\u2212";

        // G28 and G30 go to the place named first. The stored one after that is not known
        QTest::newRow("G28 alone") << "G28\nM5" << "Fits, 30 mm spare at X\u2212";
        QTest::newRow("G30 alone") << "G30\nX30 Y30 Z-40" << "Goes 20 mm past Z\u2212";
        QTest::newRow("G28 by way of") << "G28 X50 Y60\nX30" << "Fits, 30 mm spare at X\u2212";
        QTest::newRow("G28 by way of outside") << "G28 X1000\nX30" << "Goes 736 mm past X+";
        QTest::newRow("G30 by way of outside") << "G30 Y200\nY30" << "Goes 40 mm past Y+";
        QTest::newRow("G28 relative") << "G91 G28 Z500\nG90\nX30" << "Goes 485 mm past Z+";
        QTest::newRow("G28 relative, in place") << "G91 G28 Z0\nG90\nX30" << "Fits, 30 mm spare at X\u2212";
        QTest::newRow("G28 after an arc") << "G17 G2 X30 Y80 I10 J0 F100\nG28 X1000\nG0 X30" << "Goes 736 mm past X+";
        QTest::newRow("G28 in inches") << "G20 G90 G28 X11\nG21 X30" << "Goes 15.4 mm past X+";
    }

    void machineCoordinates()
    {
        QFETCH(QString, lines);
        QFETCH(QString, expected);
        QCOMPARE(text("G21 G90\nG0 X10 Y80 Z5\n" + lines + '\n'), expected);
    }

    void machineCoordinatesFirst()
    {
        // Nothing moved before that the parser could go on with
        QCOMPARE(text("G21 G90\nG28 X1000\n"), QString("Goes 736 mm past X+"));
        QCOMPARE(text("G21 G90\nG53 G0 X5\n"), QString("Goes 5 mm past X+"));
        QCOMPARE(text("G53 G0 Z0\n"), QString("Fits"));

        // The usual beginning: up from wherever it is, which is no way at all
        GcodeViewParse p;
        parse(p, "G21\nG91 G28 Z0\nG90\nG0 X30 Y80 Z5\n");
        QCOMPARE(p.notes().unclear(), QString());
        QCOMPARE(fitText(check(p), table()), QString("Fits, 50 mm spare at X\u2212"));
        parse(p, "G21\nG91 G28 Z5\nG90\nG0 X30 Y80 Z5\n");
        QCOMPARE(p.notes().unclear(), QString("G91"));
    }

    void machineCoordinatesOutsideAreRed()
    {
        GcodeViewParse p;
        parse(p, "G21 G90\nG0 X10 Y80 Z5\nG28 X1000\nG0 X30\nG53 G0 Y3\nG0 X40 Y80\n");
        QVERIFY(check(p).outside);
        QCOMPARE(reds(p), QList<int>({ 1, 3 }));
    }

    void bothTravelDirections()
    {
        const bool plus[3] = { false, false, false };
        MachineLimits l;
        l.setTravel(QVector3D(300, 200, 80));
        l.learnDirections(QVector3D(4, 4, -4), plus);

        GcodeViewParse p;
        parse(p, "G21 G90\nG0 X0 Y0 Z5\nX250 Y20\n");
        QCOMPARE(fitText(check(p, QVector3D(20, 30, -20), l), l), QString("Fits, 20 mm spare at X\u2212"));
        QCOMPARE(fitText(check(p, QVector3D(60, 30, -20), l), l), QString("Goes 10 mm past X+"));
        QCOMPARE(reds(p), QList<int>({ 1 }));
        // Red is taken back
        check(p, QVector3D(20, 30, -20), l);
        QCOMPARE(reds(p), QList<int>());
    }

    void anEmptyProgramIsNotChecked()
    {
        QVector<LineSegment> none;
        const FitResult r = checkFit(none, {}, OFFSET, table());
        QVERIFY(!r.checked && !r.fits);
        QCOMPARE(fitText(r, table()), QString());
        QCOMPARE(text("G21 G90\nM3 S1000\nM5\n"), QString());
    }

    void withoutLimitsNothingIsClaimed()
    {
        MachineLimits l = table();
        l.clearHomed();
        GcodeViewParse p;
        parse(p, "G21 G90\nG0 X1000 Y10\n");
        FitResult r = check(p, OFFSET, l);
        QVERIFY(!r.checked && !r.fits);
        QCOMPARE(fitText(r, l), QString("Home to see limits"));
        QCOMPARE(reds(p), QList<int>());

        l = table();
        l.setTravel(QVector3D(284, 180, 0));
        r = check(p, OFFSET, l);
        QVERIFY(!r.checked && !r.fits);
        QCOMPARE(fitText(r, l), QString("Machine size unknown"));
    }

    void anArcCountsWhereItIsWidest()
    {
        // The straight pieces it is drawn with stay inside of it
        for (double precision : { 5.0, 60.0 }) {
            GcodeViewParse p;
            const double a = qDegreesToRadians(-32.0);
            const QString from = QString("X%1 Y%2").arg(100 * cos(a), 0, 'f', 4).arg(100 * sin(a) + 80, 0, 'f', 4);
            const double b = qDegreesToRadians(21.0);
            const QString to = QString("X%1 Y%2").arg(100 * cos(b), 0, 'f', 4).arg(100 * sin(b) + 80, 0, 'f', 4);
            const QString centre = QString("I%1 J%2").arg(-100 * cos(a), 0, 'f', 4).arg(-100 * sin(a), 0, 'f', 4);
            parse(p, "G21 G90 G17\nG0 Z5 " + from + "\nG3 " + to + ' ' + centre + " F500\n", precision);
            // widest at X100: 264 is the end
            QCOMPARE(fitText(check(p, QVector3D(-120, -160, -20)), table()), QString("Fits, 20 mm spare at X+"));
            QCOMPARE(fitText(check(p, QVector3D(-99.5, -160, -20)), table()), QString("Goes 0.5 mm past X+"));
            QVERIFY(reds(p).count() >= 1);
        }
    }

    void arcsInAnyDirectionAndPlane()
    {
        // The short way does not pass the top, the long one does
        QCOMPARE(text("G21 G90 G17\nG0 X100 Y140 Z5\nG2 X120 Y120 I0 J-20 F500\n"), QString("Fits, 20 mm spare at Y+"));
        QCOMPARE(text("G21 G90 G17\nG0 X100 Y140 Z5\nG3 X120 Y120 I0 J-20 F500\n"), QString("Fits, 20 mm spare at Y+"));
        QCOMPARE(text("G21 G90 G17\nG0 X80 Y150 Z5\nG2 X120 Y150 I20 J0 F500\n"), QString("Goes 10 mm past Y+"));
        QCOMPARE(text("G21 G90 G17\nG0 X80 Y150 Z5\nG3 X120 Y150 I20 J0 F500\n"), QString("Fits, 10 mm spare at Y+"));
        // A full circle
        QCOMPARE(text("G21 G90 G17\nG0 X100 Y100 Z5\nG2 I0 J35 F500\n"), QString("Goes 10 mm past Y+"));
        QCOMPARE(text("G21 G90 G17\nG0 X80 Y150 Z5\nG2 X120 Y150 R20 F500\n"), QString("Goes 10 mm past Y+"));
        // By the right hand rule around +Y: G3 goes from +X over -Z to -X
        QCOMPARE(text("G21 G90 G18\nG0 X120 Y80 Z-10\nG3 X80 Z-10 I-20 K0 F500\n"), QString("Goes 10 mm past Z\u2212"));
        QCOMPARE(text("G21 G90 G18\nG0 X120 Y80 Z-15\nG2 X80 Z-15 I-20 K0 F500\n"), QString("Fits, 80 mm spare at Y+"));
        QCOMPARE(text("G21 G90 G19\nG0 X120 Y60 Z-10\nG3 Y100 Z-10 J20 K0 F500\n"), QString("Goes 10 mm past Z\u2212"));
        QCOMPARE(text("G21 G90 G19\nG0 X120 Y60 Z-10\nG2 Y100 Z-10 J20 K0 F500\n"), QString("Fits, 60 mm spare at Y+"));
    }

    void halfCirclesByRadius()
    {
        // By rounding the root of 4R2 - d2 is that of a negative number
        const QString begin = "G21 G90 G17\n";
        const QVector3D zero(20, 20, -20);
        const bool plus[3] = { true, true, true };
        MachineLimits l;
        l.setTravel(QVector3D(300, 180, 45));
        l.learnDirections(QVector3D(1, 1, -1), plus);
        const auto of = [&](const QString &lines) {
            GcodeViewParse p;
            parse(p, begin + lines);
            return p.notes().unclear() + fitText(check(p, zero, l), l);
        };
        QCOMPARE(of("G0 X87.173 Y154.73 Z5\nG2 X160.351 Y154.73 R36.589 F2000\nG0 X160.351 Y60\n"),
            QString("Goes 31.4 mm past Y+"));
        QCOMPARE(of("G0 X178.24 Y118.614 Z5\nG2 X178.24 Y178.252 R29.819 F2000\nG0 Z5\n"),
            QString("Goes 18.3 mm past Y+"));
        // Its end counts in any case
        QCOMPARE(of("G0 X178.24 Y18.614 Z5\nG3 X178.24 Y178.252 R79.819 F2000\n"), QString("Goes 18.3 mm past Y+"));
        // The controller refuses these
        QCOMPARE(of("G0 X10 Y10 Z5\nG2 X30 Y10 R9 F2000\n").left(2), QString("R9"));
        QCOMPARE(of("G0 X10 Y10 Z5\nG2 X10 Y10 R9 F2000\n").left(2), QString("R9"));
        QCOMPARE(of("G0 X10 Y10 Z5\nG2 X30 Y10 I10 R10 F2000\n").left(3), QString("R10"));
    }

    void arcsByRadiusAtRandom()
    {
        // Against the same arc by plain geometry, from the numbers as they are written
        QRandomGenerator random(20271228);
        const auto places = [&](double low, double high) {
            return QString::number(low + random.generateDouble() * (high - low), 'f', 3);
        };
        int outside = 0;
        for (int i = 0; i < 5000; i++) {
            const QString r = places(1, 40), x = places(60, 180), y = places(30, 130);
            const double radius = r.toDouble();
            const double angle = random.bounded(4) * M_PI / 2 + (i % 2 ? random.generateDouble() * M_PI / 2 : 0);
            const double chord = i % 3 ? 2 * radius : radius * (0.1 + 1.8 * random.generateDouble());
            const QString toX = QString::number(x.toDouble() + chord * cos(angle), 'f', 3);
            const QString toY = QString::number(y.toDouble() + chord * sin(angle), 'f', 3);
            const bool clockwise = random.bounded(2);

            const double x0 = x.toDouble(), y0 = y.toDouble(), x1 = toX.toDouble(), y1 = toY.toDouble();
            const double d = hypot(x1 - x0, y1 - y0);
            const double h = sqrt(qMax(0.0, radius * radius - d * d / 4)) * (clockwise ? -1 : 1);
            const double cx = (x0 + x1) / 2 - h * (y1 - y0) / d, cy = (y0 + y1) / 2 + h * (x1 - x0) / d;
            // The short way round, so a side is reached if it lies beyond the chord
            double top = qMax(y0, y1), right = qMax(x0, x1), bottom = qMin(y0, y1), left = qMin(x0, x1);
            const auto passes = [&](double px, double py) {
                const double side = (x1 - x0) * (py - y0) - (y1 - y0) * (px - x0);
                return clockwise ? side > 1e-9 : side < -1e-9;
            };
            const double reach = hypot(x0 - cx, y0 - cy);
            if (passes(cx, cy + reach)) top = cy + reach;
            if (passes(cx, cy - reach)) bottom = cy - reach;
            if (passes(cx + reach, cy)) right = cx + reach;
            if (passes(cx - reach, cy)) left = cx - reach;

            const QString program = QString("G21 G90 G17\nG0 X%1 Y%2 Z5\nG%3 X%4 Y%5 R%6 F500\n")
                .arg(x, y, clockwise ? "2" : "3", toX, toY, r);
            GcodeViewParse p;
            parse(p, program);
            QVERIFY2(p.notes().unclear().isEmpty(), qPrintable(program));
            // Work zero is chosen so that the top or the right side is close to the end
            const double beyond = random.generateDouble() * 4 - 2;
            const bool byTop = random.bounded(2);
            const FitResult f = check(p, byTop ? QVector3D(-280 - left + 5, beyond - top, -20)
                                               : QVector3D(beyond - right, -175 - bottom, -20));
            if (qAbs(beyond) < 0.05) continue;
            QVERIFY2(f.checked && f.fits == (beyond < 0), qPrintable(program));
            QVERIFY2(f.axis == (byTop ? 1 : 0) && f.side == 1, qPrintable(program));
            QVERIFY2(qAbs(f.amount - qAbs(beyond)) < 0.05, qPrintable(program));
            outside += !f.fits;
        }
        QVERIFY(outside > 2000);
    }

    void aVeryShortArcIsNoCircle()
    {
        // 0.05 mm of a circle of 1 m: less than 1e-4 of a turn, and the controller goes only that far
        QCOMPARE(text("G21 G90 G17\nG0 X100 Y80 Z5\nG3 X100 Y80.05 I-1000 J0 F500\n"),
            QString("Fits, 79.9 mm spare at Y+"));
        QCOMPARE(text("G21 G90 G17\nG0 X100 Y80 Z5\nG3 X100 Y80 I-1000 J0 F500\n").left(4), QString("Goes"));
    }

    void whatCannotBePlacedIsNotSilent()
    {
        QVector<LineSegment> segments;
        LineSegment s(QVector3D(0, 0, 0), QVector3D(50, 60, 0), 0);
        s.setModelEnd(QVector3D(50, 60, 0));
        segments << s;
        s.setModelEnd(QVector3D(qQNaN(), 60, 0));
        segments << s;
        FitResult r = checkFit(segments, {}, OFFSET, table());
        QVERIFY(!r.fits);
        QCOMPARE(fitText(r, table()), QString("Fit not checked"));
        segments.removeLast();
        r = checkFit(segments, { { 0, 1, float(qQNaN()) } }, OFFSET, table());
        QCOMPARE(fitText(r, table()), QString("Fit not checked"));
    }

    void anArcFromAnUnknownHeight()
    {
        // Only where it ends is known, not what is drawn on the way
        QCOMPARE(text("G21 G90 G17\nG0 X30 Y80\nG2 X100 Y80 I35 J0 Z5 F500\n"), QString("Fits, 45 mm spare at Y+"));
        QCOMPARE(text("G21 G90 G17\nG0 X30 Y80 Z5\nG53 G0 Z-39\nG2 X100 Y80 R50 Z5 F500\n"),
            QString("Fits, 50 mm spare at X\u2212"));
        QCOMPARE(text("G21 G90 G17\nG0 X30 Y80\nG2 X100 Y80 I35 J0 Z-30 F500\n"), QString("Goes 10 mm past Z\u2212"));
    }

    void linesThatMoveNothingAfterAnArc()
    {
        // To the parser each of these is one more arc, without a centre
        const QString arc = "G21 G90 G17\nG0 X80 Y80 Z5\nG2 X120 Y80 I20 J0 F500\n";
        QCOMPARE(text(arc + "M5\nS100\nG4 P1\nM30\n"), QString("Fits, 60 mm spare at Y+"));
    }

    void comments_data()
    {
        QTest::addColumn<QString>("line");
        QTest::addColumn<QString>("unclear");

        QTest::newRow("plain") << "(cavity)" << "";
        // A comment ends at the first bracket. What is left is refused as a whole, and moves nothing
        QTest::newRow("in brackets") << "(cavity (with bosses))" << "";
        QTest::newRow("with words for the parser") << "( zero: X0 Y0 (between the pieces) )" << "";
        QTest::newRow("with a mode") << "(rel (G91))" << "";
        QTest::newRow("after a word") << "G0 X30 (to the side)" << "";
        QTest::newRow("to the end of the line") << "G0 X30 ; (G91 (G20" << "";
        QTest::newRow("never closed") << "G0 X30 (on 5" << "(";
        // More than the parser sees, or something else
        QTest::newRow("a word that only the controller sees") << "(a (b) G0 X900" << "(";
        QTest::newRow("text") << "(a (b) and c)" << "(";
        QTest::newRow("text after a comma") << "( zero: X0 Y0 = centre (between), Z0 = top (never cut) )" << "(";
        QTest::newRow("on for the controller only") << "(a (b) M8)" << "(";
        QTest::newRow("only text") << "to the side" << "totheside";
        // Words that only the controller sees, and the parser sees none at all or others
        QTest::newRow("a macro behind a comment") << "(a) M98 P100 ; )" << "(";
        QTest::newRow("a tool change behind a comment") << "(a) M6 ; )" << "(";
        QTest::newRow("a system behind a comment") << "(a) G55 ; )" << "(";
        QTest::newRow("the end behind a comment") << "(a) M30 ; b)" << "(";
        QTest::newRow("a plus sign") << "X+30 (a)" << "";
        // Grbl refuses these, and FluidNC drops the bracket and moves
        QTest::newRow("a word that is taken for a comment") << "(a) X900 )" << "(";
        QTest::newRow("a place and a bracket") << "X900 )" << "(";
        QTest::newRow("a bracket and a place") << ") X900" << "(";
        QTest::newRow("words, then a comment in brackets") << "G0 X900 Y70 (a (b))" << "(";
        QTest::newRow("words, then text") << "G0 X30 (to (the) side)" << "(";
        QTest::newRow("a variable") << "(a (b) X#5)" << "(";
        QTest::newRow("the end") << "(a (b) M30)" << "(";
        QTest::newRow("a mode that only the parser sees") << "(G91 (b))" << "(";
    }

    void comments()
    {
        QFETCH(QString, line);
        QFETCH(QString, unclear);
        GcodeViewParse p;
        parse(p, "G21 G90\nG0 X30 Y80 Z5\n" + line + "\nX40 Y80 Z5\n");
        QCOMPARE(p.notes().unclear(), unclear);
        if (unclear.isEmpty()) QCOMPARE(fitText(check(p), table()), QString("Fits, 50 mm spare at X\u2212"));
    }

    void systemCommands_data()
    {
        QTest::addColumn<QString>("line");
        for (const char *line : { "$J=G21X900F500", "$H", "$$", "$", "[ESP800]", "{1}", "#1=5", "#<a>=5", "%" })
            for (const char *form : { "%1", "%1 (x)", "(x) %1", "  %1", "%1 ; x", "%1 (a (b))", "(a (b)) %1", "N10 %1 (x)",
                                      "/%1 (x)", "(x)%1(y)" }) {
                const QString text = QString(form).replace("%1", line);
                QTest::newRow(qPrintable(text)) << text;
            }
    }

    void systemCommands()
    {
        // The controller may do anything in these
        QFETCH(QString, line);
        GcodeViewParse p;
        parse(p, "G21 G90\nG0 X30 Y80 Z5\n" + line + "\nX40 Y80 Z5\n");
        QVERIFY(!p.notes().unclear().isEmpty());
        QCOMPARE(p.notes().unclearLine(), 3);
        QVERIFY(!FitNotes::isHarmless(line, "G54"));
    }

    // Reads a line strictly, and follows it from place if this test knows all of its words
    static Reader follow(const QString &line, QStringList &read, double place[3], double low[3], double high[3], bool &absolute, double &unit)
    {
        static const QRegularExpression bad("[^\\t -~]|[?!~]");
        static const QRegularExpression comment("\\([^)]*(\\)|$)");
        static const QRegularExpression strict("^([A-Z][-+]?(\\d+(\\.\\d*)?|\\.\\d+))*$");
        static const QRegularExpression word("([A-Z])([^A-Z]+)");

        if (line.contains(bad)) return NotRead;
        // A ';' in a comment is a part of it, so those go first
        QString rest;
        for (int i = 0; i < line.length();) {
            const QRegularExpressionMatch m = comment.match(line, i, QRegularExpression::NormalMatch,
                QRegularExpression::AnchoredMatchOption);
            if (m.hasMatch()) i = m.capturedEnd();
            else if (line[i] == ';') break;
            else rest += line[i++];
        }
        rest = rest.remove(QRegularExpression("[ \\t]")).toUpper();
        if (QString(rest).remove(')').isEmpty()) return Followed;
        if (!rest.contains(strict)) return NotRead;

        Reader reader = Followed;
        double to[3];
        bool given[3] = { false, false, false }, machine = false;
        QRegularExpressionMatchIterator words = word.globalMatch(rest);
        while (words.hasNext()) {
            const QRegularExpressionMatch m = words.next();
            read << m.captured();
            const char letter = m.captured(1).at(0).toLatin1();
            const double value = m.captured(2).toDouble();
            if (letter >= 'X') {
                to[letter - 'X'] = value;
                given[letter - 'X'] = true;
            } else if (letter == 'G') {
                if (value == 90 || value == 91) absolute = value == 90;
                else if (value == 20 || value == 21) unit = value == 20 ? 25.4 : 1;
                else if (value == 53) machine = true;
                else if (value != 0 && value != 1 && value != 17 && value != 54 && value != 94 && value != 40
                    && value != 49 && value != 80 && value != 4 && value != 18 && value != 19 && value != 61) reader = NotFollowed;
            } else if (!strchr("FNST", letter) && !(letter == 'M' && value < 10 && value != 6) && letter != 'P') {
                reader = NotFollowed;
            }
        }
        if (reader == NotFollowed) return reader;
        for (int i = 0; i < 3; i++) {
            if (!given[i]) continue;
            place[i] = (absolute || machine ? 0 : place[i]) + to[i] * unit - (machine ? OFFSET[i] : 0);
            low[i] = qMin(low[i], place[i]);
            high[i] = qMax(high[i], place[i]);
        }
        return Followed;
    }

    void linesChangedAtRandom()
    {
        // Either a line is read as another, strict reader does it, or it stops the check
        const QStringList good = { "G0 X40 Y60", "G1 X12.5 Y80 F500", "X100 Y-5.25", "G91", "G90", "Z-3", "G0 Z5",
            "N10 G1 X20 (to the side)", "M3 S1000", "G21", "G1 X60 ; X900", "(cavity (with bosses))", "G53 G0 Z0",
            "G90 G1 X-3 Y+4 Z.5", "T1", "G4 P1", "(a) Y30 (b)",
            "(a) M98 P100 ; )", "(a) M6 ; )", "(a ; b) X35", "X35 ; (a) )", "; (a) X35", "(a (b) ; c) X35", "(a ; (b) X35",
            "(a) M5 (b) ; (c) M3", ") (a) ; X35", "(a) ; (b) X35 )", "(a) X35 (b", "((a)) X35 ((b)" };
        const QString characters = "XYZGMFSNRIJKPABE0123456789012345.-+ ()();/[]#<>=,:*%$?!~\t\r\x18\x7f" + QString("\u00e9\u20ac\u0085");
        QRandomGenerator random(20271229);
        int followed = 0, stopped = 0, moved = 0;
        for (int i = 0; i < 60000; i++) {
            double place[3] = { 30, 80, 5 }, low[3] = { 30, 80, 5 }, high[3] = { 30, 80, 5 }, unit = 1;
            bool absolute = true;
            Reader reader = Followed;
            bool same = true;
            QString program = "G21 G90 G54 F500\nG0 X30 Y80 Z5\n";
            QStringList changed;
            for (int l = 0; l < 3; l++) {
                QString line = good[random.bounded(good.count())];
                for (int n = random.bounded(3); n > 0; n--) {
                    const int at = random.bounded(line.length() + 1);
                    const QChar c = characters[random.bounded(characters.length())];
                    const int what = random.bounded(3);
                    if (what == 0) line.insert(at, c);
                    else if (what == 1) line.remove(at, 1);
                    else line.replace(at, 1, c);
                }
                changed << line;
                line = line.trimmed();
                QStringList read, parsed;
                reader = qMin(reader, follow(line, read, place, low, high, absolute, unit));
                // The parser must have the same words, all of them, if there are any
                foreach (const QByteArray &word, GcodePreprocessorUtils::splitCommand(GcodePreprocessorUtils::removeComment(line)))
                    parsed << QString(word).toUpper();
                same = same && (read.isEmpty() || read.replaceInStrings("+", "") == parsed);
            }
            GcodeParser gp;
            foreach (const QString &line, program.split('\n') + changed) gp.addCommand(line.trimmed());
            GcodeViewParse p;
            p.updateFromParser(&gp, 5, true);
            const FitResult f = check(p);
            const QString shown = QString(changed.join(" | ")).replace('\r', "\\r");
            const bool stops = !p.notes().unclear().isEmpty() || !p.isComplete() || f.unplaced;
            if (stops) {
                stopped++;
                continue;
            }
            QVERIFY2(reader != NotRead, qPrintable(shown));
            QVERIFY2(same, qPrintable("read in another way: " + shown));
            if (reader == NotFollowed) continue;
            followed++;
            moved += low[0] != high[0];
            const MachineLimits l = table();
            double over = 0, spare = 1e9;
            for (int axis = 0; axis < 3; axis++) {
                const double up = l.max()[axis] - high[axis] - OFFSET[axis], down = low[axis] + OFFSET[axis] - l.min()[axis];
                over = qMax(over, -qMin(up, down));
                if (axis < 2) spare = qMin(spare, qMin(up, down));
            }
            if (qAbs(over) < 0.02 && over != 0) continue;
            QVERIFY2(f.checked && f.fits == (over == 0), qPrintable(shown));
            QVERIFY2(qAbs(f.amount - (over > 0 ? over : spare)) < 0.02, qPrintable(shown));
        }
        QVERIFY(followed > 5000 && stopped > 20000 && moved > 2500);
    }

    void aCommentThatOnlyTheParserFollows()
    {
        // It takes this for a place, and that is not where the next moves start
        const QString begin = "G21 G90 G17\nG0 X30 Y80 Z5\n(X0 (left))\n";
        QCOMPARE(text(begin + "Y90\n"), QString("Fits, 50 mm spare at X\u2212"));
        GcodeViewParse p;
        parse(p, begin + "G91 X10\n");
        QCOMPARE(p.notes().unclear(), QString("G91"));
    }

    void arcsWithoutAnyZ()
    {
        // As for a laser. The 3D view does not show these
        QCOMPARE(text("G21 G90 G17\nG0 X80 Y150\nG2 X120 Y150 I20 J0 F500\nM5\n"), QString("Goes 10 mm past Y+"));
        QCOMPARE(text("G21 G90 G17\nG0 X240 Y100\nG3 X270 Y130 I0 J30 F500\n"), QString("Goes 6 mm past X+"));
        QCOMPARE(text("G21 G90 G17\nG0 X240 Y100\nG3 X250 Y110 I0 J10 F500\n"), QString("Fits, 14 mm spare at X+"));
    }

    void inches()
    {
        QCOMPARE(text("G20 G90\nG0 X1 Y1 Z0.1\nX10\n"), QString("Fits, 10 mm spare at X+"));
        // The same number is another place after a change, until it is given again
        QCOMPARE(text("G21 G90\nG0 X100 Y50 Z5\nG20\nY2\n"), QString("Fits, 70 mm spare at Y\u2212"));
    }

    void relativeMovesAddUp()
    {
        QCOMPARE(text("G21 G90\nG0 X100 Y50 Z5\nG91\nX100\nX80\nG90\n"), QString("Goes 16 mm past X+"));
    }

    void notes_data()
    {
        QTest::addColumn<QString>("program");
        QTest::addColumn<QString>("unclear");
        const QString begin = "G21 G90\nG0 X10 Y10 Z5\n";

        QTest::newRow("plain") << begin + "G54 G17 G40 G49 G80 G94\nN10 T1 M6\nM3 S1000\nG4 P1\nG1 X5 Y5 Z-1 F300\nM5 M9\nG53 G0 Z0\nM30\n" << "";
        QTest::newRow("temporary zero") << begin + "G92 X0\n" << "G92";
        QTest::newRow("zero in the program") << begin + "G10 L20 P1 X0\n" << "G10";
        QTest::newRow("tool length") << begin + "G43.1 Z10\n" << "G43.1";
        QTest::newRow("probing") << begin + "G38.2 Z-10 F50\n" << "G38.2";
        QTest::newRow("canned cycle") << begin + "G81 X5 Z-3 R1\n" << "G81";
        QTest::newRow("the first one counts") << begin + "G92 X0\nG10 L20 P1 X0\n" << "G92";
        QTest::newRow("a setting") << begin + "$110=500\n" << "$110=500";
        QTest::newRow("homing") << begin + "$H\n" << "$H";
        QTest::newRow("homing with a comment") << begin + "$H (home)\n" << "$H";
        QTest::newRow("a jog") << begin + "$J=G91X10F100\n" << "$J=G91X10F100";
        QTest::newRow("a variable") << begin + "#100=5\n" << "#100=5";
        QTest::newRow("a mode after the move") << begin + "G0 X5 G91\n" << "G91";
        QTest::newRow("a mode before the move") << begin + "G91 G0 X5\n" << "";
        QTest::newRow("relative from the start") << "G21 G91\nG0 X10\n" << "G91";
        QTest::newRow("relative after homing") << begin + "G28\nG91 X5\n" << "G91";
        QTest::newRow("relative after a tool change") << begin + "M6 T2\nG91\nZ5\n" << "G91";
        QTest::newRow("given after a tool change") << begin + "M6 T2\nX5 Y5\n" << "";
        QTest::newRow("no G0 or G1") << "G21 G90\nX10 Y10\n" << "X10";
        QTest::newRow("an arc from nowhere") << "G21 G90 G17\nG2 X10 Y10 I5 F100\n" << "G2";
        QTest::newRow("an arc after G28") << begin + "G28 X0\nG2 X10 Y10 I5 F100\n" << "G2";
        QTest::newRow("a negative radius") << begin + "G2 X20 Y10 R-20 F100\n" << "R-20";
        QTest::newRow("a radius in another plane") << begin + "G18 G2 X20 Z5 R20 F100\n" << "R20";
        QTest::newRow("an axis twice") << begin + "X5 X900\n" << "X900";
        QTest::newRow("a move with a tool change") << begin + "M6 T1 X900\n" << "M6";
        QTest::newRow("an arc to a place of the machine") << begin + "G17\nG53 G2 X20 Y10 I5 F100\n" << "I5";
        // Refused, so that the next lines start from another place
        QTest::newRow("an arc with two radii") << begin + "G17\nG2 X20 Y10 I6 J0 F100\n" << "G2";
        QTest::newRow("an arc in the other plane") << begin + "G17\nG2 X20 Y10 K5 F100\n" << "G2";
        QTest::newRow("an arc that only sinks") << begin + "G17 G91\nG3 Z2 I5 F100\n" << "G3";
        QTest::newRow("a line with a centre") << begin + "G1 X20 I5 F100\n" << "I5";
        QTest::newRow("a line with a word too many") << begin + "G1 X20 P5 F100\n" << "P5";
        QTest::newRow("a character that is none") << begin + "G0 X20, Y5\n" << "G0X20,Y5";
        QTest::newRow("an expression") << begin + "XABS[-900]\n" << "XABS[-900]";
        QTest::newRow("an expression after a word") << begin + "S100 XABS[-900]\n" << "S100XABS[-900]";
        QTest::newRow("an expression with a sign") << begin + "X-[900]\n" << "X-[900]";
        QTest::newRow("a status request") << begin + "?G0 X900\n" << "?";
        QTest::newRow("a start") << begin + "~G1 X900\n" << "~";
        QTest::newRow("a hold") << begin + "M5 !\n" << "!";
        QTest::newRow("a status request in between") << begin + "F500 ?X900\n" << "?";
        QTest::newRow("a request in a comment") << begin + "M5 (on?)\n" << "?";
        QTest::newRow("a letter that is sent as a byte") << begin + QString("M5 (caf\u00e9)\n") << QString("\u00e9");
        QTest::newRow("a jog cancel") << begin + "M5" + QChar(0x85) + "\n" << QString(QChar(0));
        QTest::newRow("a reset") << begin + "M5" + QChar(0x18) + "\n" << QString(QChar(0));
        QTest::newRow("a line ending in the line") << begin + "M5\rX900\n" << QString(QChar(0));
        QTest::newRow("tabs and a line ending") << begin + "G0\tX20\t\r\n" << "";
        QTest::newRow("a space in a number") << begin + "G0 X1 0\n" << "G0X10";
        QTest::newRow("a block that may be skipped") << begin + "/G0 X20\n" << "/G0X20";
        QTest::newRow("a letter that Grbl does not know") << begin + "G0 X20 A5\n" << "G0X20A5";
        QTest::newRow("a feed twice") << begin + "G1 X20 F5 F6\n" << "F6";
        QTest::newRow("two units") << begin + "G20 G21 X20\n" << "G21";
        QTest::newRow("a code with two decimals") << begin + "G0.04 X20\n" << "G0.04";
        QTest::newRow("a macro") << begin + "M100\n" << "M100";
        QTest::newRow("a letter without a number") << begin + "G0 X20 Y\n" << "G0X20Y";
        QTest::newRow("after the end, by the machine") << begin + "M30\nG53 G0 X5\n" << "M30";
        QTest::newRow("an arc without a centre") << begin + "G2 X20 Y10 F100\n" << "G2";
        QTest::newRow("after the end") << begin + "M30\nG0 X5\n" << "M30";
        QTest::newRow("a subprogram") << begin + "M98 P100\n" << "M98";
    }

    void notes()
    {
        QFETCH(QString, program);
        QFETCH(QString, unclear);
        GcodeViewParse p;
        parse(p, program);
        QCOMPARE(p.notes().unclear(), unclear);
    }

    void refusedLines_data()
    {
        QTest::addColumn<QString>("line");
        QTest::addColumn<QString>("unclear");

        // After G21 G90 G17 and a G0
        QTest::newRow("no feed") << "G1 X20" << "G1";
        QTest::newRow("a feed of 0") << "G1 X20 F0" << "G1";
        QTest::newRow("a feed that is taken back") << "G1 X20 F500\nX30 F0" << "X30";
        QTest::newRow("a feed on another line") << "F500\nG1 X20\nY20" << "";
        QTest::newRow("an arc without a feed") << "G2 X20 Y10 I5 J0" << "G2";
        QTest::newRow("only the mode, without a feed") << "G1" << "G1";
        QTest::newRow("a rapid") << "G0 X20" << "";
        QTest::newRow("a feed move in machine coordinates") << "G53 G1 X-100" << "G1";
        QTest::newRow("a full circle without an end") << "G2 I5 J0 F500" << "G2";
        QTest::newRow("only the mode of an arc") << "G2 F500" << "G2";
        QTest::newRow("an arc that only sinks") << "G2 Z2 I5 J0 F500" << "G2";
        QTest::newRow("a full circle") << "G2 X10 Y10 I5 J0 F500" << "";
        QTest::newRow("a dwell without a time") << "G4" << "G4";
        QTest::newRow("a dwell") << "G4 P1" << "";
        QTest::newRow("inverse time") << "G93" << "G93";
        QTest::newRow("two spindle codes") << "M3 M5" << "M5";
        QTest::newRow("two coolant codes") << "M7 M8" << "M8";
        QTest::newRow("two ends") << "M0 M30" << "M30";
        QTest::newRow("of different kinds") << "M5 M9 M0" << "";
        QTest::newRow("a move and G80") << "G0 G80" << "G80";
        QTest::newRow("a dwell and a place of the machine") << "G4 P1 G53" << "G53";
        QTest::newRow("two stored places") << "G28.1 G30.1" << "G30.1";
        QTest::newRow("twice the same") << "G40 G40" << "G40";
        QTest::newRow("a move and a stored place") << "G0 G28 Z5" << "G28";
        QTest::newRow("a move and G49") << "G49 G0 Z5" << "G0";
        QTest::newRow("G49 and a place") << "G49 Z5" << "Z5";
        QTest::newRow("a header") << "G17 G21 G40 G49 G54 G80 G90 G94" << "";
        QTest::newRow("a stored place after G80") << "G80\nG28 Z5" << "Z5";
        QTest::newRow("G53 after an arc") << "G2 X10 Y10 I5 J0 F500\nG53" << "G53";
        QTest::newRow("modes with a tool change") << "M6 T2 G91" << "M6";
        QTest::newRow("a feed with a tool change") << "M6 T2 F500" << "M6";
        const QString longest = "G1 X20.0000 F500" + QString("0").repeated(65);
        QTest::newRow("as long as it may be") << longest << "";        // 79 without the spaces
        QTest::newRow("too long") << longest + '0' << longest.simplified().remove(' ') + '0';
        QTest::newRow("a long comment") << "G0 X20 (" + QString("a b").repeated(40) + ")" << "";
    }

    void refusedLines()
    {
        QFETCH(QString, line);
        QFETCH(QString, unclear);
        GcodeViewParse p;
        parse(p, "G21 G90 G17\nG0 X10 Y10 Z5\n" + line + "\n");
        QCOMPARE(p.notes().unclear(), unclear);
    }

    void linesTheSimulatorRefuses()
    {
        // tools/grblmodel.py is the judge: a program with a line it refuses never "Fits"
        const QStringList words = { "G0", "G1", "G2", "G3", "G4", "G17", "G18", "G19", "G20", "G21", "G28", "G30",
            "G28.1", "G40", "G49", "G53", "G54", "G55", "G61", "G80", "G90", "G91", "G91.1", "G93", "G94", "M0", "M3",
            "M4", "M5", "M6", "M7", "M8", "M9", "M30", "X10", "X12", "Y10", "Y15", "Z4", "I5", "J2.5", "J0", "K1",
            "R20", "F0", "F300", "P1", "S500", "T2", "N10", "L2" };
        const QStringList good = { "G1 X20 F500", "G0 X12 Y12", "X14", "G2 X20 Y10 I5 J0", "G4 P1", "G91", "G90", "F400",
            "M3 S1000", "G53 G0 Z-5", "G28 Z4", "G80", "G1", "G0", "M5 M9", "G3 X12 Y12 R30", "G20", "G21", "G18" };
        QRandomGenerator random(20271230);
        QList<QStringList> programs;
        for (int i = 0; i < 20000; i++) {
            QStringList program = { "G21 G90 G17 G54", "G0 X10 Y10 Z5" };
            for (int l = 0; l < 3; l++) {
                QStringList line = QString(good[random.bounded(good.count())]).split(' ');
                if (random.bounded(3) == 0) line.clear();
                for (int n = random.bounded(3); n > 0 || line.isEmpty(); n--)
                    line.insert(random.bounded(line.count() + 1), words[random.bounded(words.count())]);
                program << line.join(' ');
            }
            programs << program;
        }

        QByteArray input;
        foreach (const QStringList &program, programs)
            input += QJsonDocument(QJsonArray::fromStringList(program)).toJson(QJsonDocument::Compact) + '\n';
        QProcess python;
        python.start("python3", { REFUSED });
        if (!python.waitForStarted()) QSKIP("no python3");
        python.write(input);
        python.closeWriteChannel();
        QVERIFY(python.waitForFinished(100000));      // ctest gives up at 120 s
        const QStringList answers = QString(python.readAllStandardOutput()).split('\n', Qt::SkipEmptyParts);
        QVERIFY2(answers.count() == programs.count(), python.readAllStandardError());

        int refused = 0, judged = 0;
        for (int i = 0; i < programs.count(); i++) {
            GcodeViewParse p;
            parse(p, programs[i].join('\n'));
            const bool stops = !p.notes().unclear().isEmpty();
            const int line = answers[i].toInt();
            refused += line > 0;
            judged += !stops;
            QVERIFY2(stops || !line, qPrintable(QString("line %1 of %2").arg(line).arg(programs[i].join(" | "))));
        }
        QVERIFY(refused > 5000 && judged > 500);
    }

    void whatAProgramTakesForGranted()
    {
        const auto of = [](const QString &program) {
            GcodeViewParse p;
            parse(p, program);
            return p.notes().assumptions();
        };
        QCOMPARE(of("G21 G90\nG0 X1\n"), 0);
        QCOMPARE(of("G90\nG0 X1\nG21\n"), int(FitNotes::Metric));
        QCOMPARE(of("G21\nG0 X1\n"), int(FitNotes::Absolute));
        QCOMPARE(of("G21 G90\nG0 X1 Y1\nG2 I5\n"), int(FitNotes::PlaneXY));
        QCOMPARE(of("G21 G90 G17\nG0 X1 Y1\nG2 I5\n"), 0);

        GcodeViewParse p;
        parse(p, "G21 G90 G55\nG0 X1 Y1\nG54 X2\nM6\nG49\n");
        // each with the line that says it first
        QCOMPARE(p.notes().systemLine(0), 3);
        QCOMPARE(p.notes().systemLine(1), 1);
        QCOMPARE(p.notes().systemLine(2), 0);
        QCOMPARE(p.notes().toolOffsetLine(), 5);
        QVERIFY(p.notes().changesTool());
        parse(p, "G21 G90\n\n(X (Y))\nG92 X0\nG10 L20 P1 X0\n");
        QCOMPARE(p.notes().unclearLine(), 4);
    }

    void harmlessCommands()
    {
        for (const char *line : { "", "M3 S1000", "G21 G90 G17", "g54", "G4 P2", "M8 (G92 X0)", "M5 ;G0 X5", "(a (b))" })
            QVERIFY2(FitNotes::isHarmless(line, "G54"), line);
        for (const char *line : { "G92 X0", "G55", "G0 X5", "G91", "G20", "$H", "G10 L20 P1 X0", "Z5", "M30",
                "%x = 5", "[x]", "G43.1 Z5", "G49", "G28", "M8 (on (now))", "M8 ?", "XABS[1]" })
            QVERIFY2(!FitNotes::isHarmless(line, "G54"), line);
    }

    void aPartOfAProgramIsNotChecked()
    {
        GcodeParser gp;
        gp.addCommand(QString("G21 G90"));
        gp.addCommand(QString("G0 X10 Y10"));
        gp.addCommand(QString("G0 X20 Y10"));
        GcodeViewParse p;
        p.updateFromParser(&gp, 5, true, [] { return true; });
        QVERIFY(!p.isComplete());
        const int revision = p.revision();
        p.reset();
        p.updateFromParser(&gp, 5, true);
        QVERIFY(p.isComplete());
        QVERIFY(p.revision() != revision);
    }

    void bigProgram()
    {
        QVector<LineSegment> segments(445000);
        for (int i = 0; i < segments.count(); i++) {
            segments[i].setModelStart(QVector3D(i % 250, (i / 250) % 150, 0));
            segments[i].setModelEnd(QVector3D((i + 1) % 250, ((i + 1) / 250) % 150, 0));
        }
        QElapsedTimer timer;
        timer.start();
        const FitResult r = checkFit(segments, {}, OFFSET, table());
        qInfo("445000 segments: %.1f ms", timer.nsecsElapsed() / 1e6);
        QVERIFY(r.fits);
    }
};

QTEST_APPLESS_MAIN(TestMachineLimits)
#include "tst_machinelimits.moc"
