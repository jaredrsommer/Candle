// This file is a part of "Candle" application.

#include <QtTest>
#include <QCoreApplication>
#include <QSettings>
#include <QTemporaryDir>

#include "utils/portable.h"

// QSettings defaults are process-wide, so the order of these slots matters
class TestPortable : public QObject
{
    Q_OBJECT

private slots:
    void withoutMarkerNothingChanges()
    {
        QTemporaryDir d;
        QVERIFY(!Portable::apply(d.path()));
        QVERIFY(!Portable::active());
        QCOMPARE(QSettings::defaultFormat(), QSettings::NativeFormat);
    }

    void markerKeepsSettingsInFolder()
    {
        QTemporaryDir d(QDir::tempPath() + "/candle shop XXXXXX");
        QFile f(d.path() + "/portable.ini");
        QVERIFY(f.open(QIODevice::WriteOnly));
        f.close();

        QVERIFY(Portable::apply(d.path()));
        QVERIFY(Portable::active());

        QCoreApplication::setOrganizationName("Candle");
        QCoreApplication::setApplicationName("Candle");
        QSettings s;
        s.setValue("a", 1);
        s.sync();
        QVERIFY(s.fileName().startsWith(d.path() + "/settings/"));
        QVERIFY(QFile::exists(s.fileName()));
    }
};

QTEST_GUILESS_MAIN(TestPortable)

#include "tst_portable.moc"
