// This file is a part of "Candle" application.
// Copyright 2015-2026 Hayrullin Denis Ravilevich

#ifndef PROGRAMSOURCE_H
#define PROGRAMSOURCE_H

#include <QByteArray>
#include <QString>
#include <QVector>

class QTextCodec;

/**
 * Backing store for lazily loaded G-code programs: the bytes of the file are
 * kept as they are and single lines are materialized on demand.
 *
 * It is a copy and not a mapping of the file: the lines are read during the
 * job, and reading a mapped file that is gone by then (a USB stick that was
 * pulled) ends the program.
 *
 * The codec is pinned at open() time to the same one QTextStream would have
 * used while reading the file, so line text decoded here is byte-identical to
 * what an eager readLine()-based load would have produced.
 */
class ProgramSource
{
public:
    ProgramSource();
    ~ProgramSource();

    ProgramSource(const ProgramSource &) = delete;
    ProgramSource &operator=(const ProgramSource &) = delete;

    /**
     * Reads the whole file. Refuses files that cannot back a lazy load (empty,
     * UTF-16, size beyond addressable int range). unreadable tells whether the
     * file could not be read to its end, so that nothing else can load it either.
     */
    bool open(const QString &fileName, QString *error = nullptr, bool *unreadable = nullptr);
    void close();

    bool isOpen() const { return !m_data.isEmpty(); }
    int size() const { return m_data.size(); }
    QTextCodec *codec() const { return m_codec; }

    // Non-owning view of raw line bytes; valid while the source stays open.
    QByteArray rawLine(int offset, int length) const;

    // Line text decoded with the load-time codec, terminated like
    // QTextStream::readLine() (line feed removed, carriage return kept).
    QString lineText(int offset, int length) const;

    /**
     * Byte-scan the text recording start offset and length of every line
     * ('\n' terminated; the terminator is not part of the recorded length).
     */
    void scanLines(QVector<int> &offsets, QVector<int> &lengths) const;

private:
    QByteArray m_data;
    QTextCodec *m_codec;
    int m_startOffset; // First line offset after a skipped BOM.
};

#endif // PROGRAMSOURCE_H
