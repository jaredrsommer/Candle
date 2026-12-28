// This file is a part of "Candle" application.

#include <QtTest>

#include "shopview/machinelimits.h"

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
};

QTEST_APPLESS_MAIN(TestMachineLimits)
#include "tst_machinelimits.moc"
