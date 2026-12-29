// This file is a part of "Candle" application.
// Copyright 2015-2026 Hayrullin Denis Ravilevich

#include "tables/programsource.h"

#include <QFile>
#include <QTextCodec>
#include <climits>
#include <new>

namespace {

// Number of BOM bytes at the head of the buffer and the codec they imply.
// Returns 0 (and an unchanged codec) when no BOM is present.
int bomLength(const char *data, int size, const char **codecName)
{
    if (size >= 3 &&
            static_cast<unsigned char>(data[0]) == 0xEF &&
            static_cast<unsigned char>(data[1]) == 0xBB &&
            static_cast<unsigned char>(data[2]) == 0xBF) {
        *codecName = "UTF-8";
        return 3;
    }

    return 0;
}

}

ProgramSource::ProgramSource() :
    m_codec(nullptr),
    m_startOffset(0)
{
}

ProgramSource::~ProgramSource()
{
}

bool ProgramSource::open(const QString &fileName, QString *error, bool *unreadable)
{
    close();
    if (unreadable) *unreadable = false;

    const auto refuse = [=](const QString &reason) {
        if (error) *error = reason;
        close();
        return false;
    };

    QFile file(fileName);

    if (!file.open(QIODevice::ReadOnly)) {
        if (unreadable) *unreadable = true;
        return refuse(file.errorString());
    }

    const qint64 size = file.size();

    if (size <= 0) return refuse(QStringLiteral("file is empty"));
    if (size > INT_MAX) return refuse(QStringLiteral("file too large for lazy load"));

    try {
        m_data.resize(static_cast<int>(size));
    } catch (const std::bad_alloc &) {
        return refuse(QStringLiteral("not enough memory for lazy load"));
    }

    qint64 done = 0;
    while (done < size) {
        const qint64 count = file.read(m_data.data() + done, size - done);
        if (count <= 0) break;
        done += count;
    }

    // Part of a program must not be taken for all of it
    if (done < size) {
        if (unreadable) *unreadable = true;
        return refuse(QStringLiteral("file could not be read to its end"));
    }

    // UTF-16 sources have a multi-byte line structure that the byte-scan
    // line index cannot represent; refuse so the caller can fall back.
    unsigned char b0 = static_cast<unsigned char>(m_data.at(0));
    unsigned char b1 = m_data.size() > 1 ? static_cast<unsigned char>(m_data.at(1)) : 0;

    if ((b0 == 0xFF && b1 == 0xFE) || (b0 == 0xFE && b1 == 0xFF))
        return refuse(QStringLiteral("UTF-16 source not supported for lazy load"));

    const char *codecName = nullptr;
    m_startOffset = bomLength(m_data.constData(), m_data.size(), &codecName);

    if (codecName) {
        m_codec = QTextCodec::codecForName(codecName);
    }

    if (!m_codec) m_codec = QTextCodec::codecForLocale();

    return true;
}

void ProgramSource::close()
{
    m_data = QByteArray();
    m_codec = nullptr;
    m_startOffset = 0;
}

QByteArray ProgramSource::rawLine(int offset, int length) const
{
    return QByteArray::fromRawData(m_data.constData() + offset, length);
}

QString ProgramSource::lineText(int offset, int length) const
{
    // Match QTextStream::readLine(): drop a trailing carriage return.
    while (length > 0 && m_data.constData()[offset + length - 1] == '\r')
        length--;

    return m_codec->toUnicode(m_data.constData() + offset, length);
}

void ProgramSource::scanLines(QVector<int> &offsets, QVector<int> &lengths) const
{
    const char *data = m_data.constData();
    const int size = m_data.size();

    offsets.clear();
    lengths.clear();
    offsets.reserve(size / 16 + 16);
    lengths.reserve(size / 16 + 16);

    int lineStart = m_startOffset;

    for (int i = m_startOffset; i < size; i++) {
        if (data[i] == '\n') {
            offsets.append(lineStart);
            lengths.append(i - lineStart);
            lineStart = i + 1;
        }
    }

    // Final line without a trailing newline.
    if (lineStart < size) {
        offsets.append(lineStart);
        lengths.append(size - lineStart);
    }
}
