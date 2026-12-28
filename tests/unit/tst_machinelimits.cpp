// This file is a part of "Candle" application.

#include <QtTest>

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

    void machineCoordinatesAreLeftOut()
    {
        // As a work coordinate Z0 is fine, but Z35 is not: nor is what the parser makes of X-200
        QCOMPARE(text("G21 G90\nG0 X10 Y80 Z5\nG53 G0 Z35\nX30\nX60\n"), QString("Fits, 30 mm spare at X\u2212"));
        QCOMPARE(text("G21 G90\nG0 X10 Y80 Z5\nG53 G0 X-200 Y-100\nX30 Y50\n"), QString("Fits, 30 mm spare at X\u2212"));
        QCOMPARE(text("G21 G90\nG0 X10 Y80 Z5\nG91 G28 Z500\nG90\nX30\nG28\nM5\nM30\n"), QString("Fits, 30 mm spare at X\u2212"));
        QCOMPARE(text("G21 G90\nG0 X10 Y80 Z5\nG30\nX30 Y30 Z-40\n"), QString("Goes 20 mm past Z\u2212"));
        // The same place again is a place in work coordinates
        QCOMPARE(text("G21 G90\nG0 X10 Y80 Z5\nG53 G0 Z-30\nZ-30\n"), QString("Goes 10 mm past Z\u2212"));
        QCOMPARE(text("G21 G90\nG0 X10 Y80 Z5\nG53 G0 X-60\nG0 X-60\n"), QString("Goes 40 mm past X\u2212"));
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
        QCOMPARE(text("G53 G0 Z0\n"), QString());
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
        QTest::newRow("a setting") << begin + "$110=500\n" << "110";
        QTest::newRow("homing") << begin + "$H\n" << "H";
        QTest::newRow("a jog") << begin + "$J=G91X10F100\n" << "JG91";
        QTest::newRow("a variable") << begin + "#100=5\n" << "100";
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
        QCOMPARE(p.notes().systems(), 3);
        QVERIFY(p.notes().changesTool() && p.notes().cancelsToolOffset());
    }

    void harmlessCommands()
    {
        for (const char *line : { "", "M3 S1000", "G21 G90 G17", "g54", "G4 P2", "M8 (G92 X0)", "M5 ;G0 X5" })
            QVERIFY2(FitNotes::isHarmless(line, "G54"), line);
        for (const char *line : { "G92 X0", "G55", "G0 X5", "G91", "G20", "$H", "G10 L20 P1 X0", "Z5", "M30",
                "%x = 5", "[x]", "G43.1 Z5", "G49", "G28" })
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
