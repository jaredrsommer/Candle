// This file is a part of "Candle" application.

#include <QtTest>

#include "widgets/framepacer.h"

class TestFramePacer : public QObject
{
    Q_OBJECT

private slots:
    void quickFramesComeAtOnce()
    {
        FramePacer p;
        QVERIFY(p.isDue(0));
        p.begin(0);
        p.end(8);
        QVERIFY(!p.isSlow());
        QVERIFY(p.isDue(40));
    }

    void slowFramesLeaveThreeTimesTheirTime()
    {
        FramePacer p;
        p.begin(1000);
        p.end(2500);
        QVERIFY(p.isSlow());
        QVERIFY(!p.isDue(2500));
        QVERIFY(!p.isDue(6999));
        QVERIFY(p.isDue(7000));
        // and it goes by the last one
        p.begin(7000);
        p.end(7010);
        QVERIFY(!p.isSlow());
        QVERIFY(p.isDue(7040));
    }

    void theRestHasALimit()
    {
        FramePacer p;
        p.begin(0);
        p.end(9000);
        QVERIFY(!p.isDue(13999));
        QVERIFY(p.isDue(14000));
    }

    void aPictureThatOnlyMovedToTheScreenIsNoFrame()
    {
        FramePacer p;
        p.begin(0);
        p.end(500);
        p.end(1900);
        QVERIFY(p.isDue(2000));
        QVERIFY(p.isSlow());
    }

    void onlyQuickFramesWhileHurrying()
    {
        FramePacer p;
        p.begin(0);
        p.end(500);
        p.setHurried(true);
        QVERIFY(!p.isDue(60000));
        p.setHurried(false);
        QVERIFY(p.isDue(60000));
        p.begin(60000);
        p.end(60010);
        p.setHurried(true);
        QVERIFY(p.isDue(60040));
    }
};

QTEST_APPLESS_MAIN(TestFramePacer)
#include "tst_framepacer.moc"
