// This file is a part of "Candle" application.

#include <QRegularExpression>
#include <cmath>
#include <cstring>

#include "fitnotes.h"
#include "gcodepreprocessorutils.h"

namespace {

// G codes that GcodeParser follows, or that do not matter for where the program goes.
// In tenths: 382 is G38.2
bool isKnown(int code)
{
    switch (code) {
    case 0: case 10: case 20: case 30:              // moves
    case 40:                                        // dwell
    case 170: case 180: case 190:
    case 200: case 210:
    case 280: case 281: case 300: case 301:
    case 400: case 490: case 530: case 610: case 800:
    case 540: case 550: case 560: case 570: case 580: case 590:
    case 900: case 910: case 911: case 940:
        return true;
    default:
        return false;
    }
}

// Of two codes of one of Grbl's modal groups in a line it refuses the line. A bit for each
int groupOf(int code)
{
    switch (code) {
    case 0: case 10: case 20: case 30: case 800: return 1;
    case 40: case 280: case 281: case 300: case 301: case 530: return 2;
    case 170: case 180: case 190: return 4;
    case 200: case 210: return 8;
    case 900: case 910: return 16;
    case 911: return 32;
    case 940: return 64;
    case 400: return 128;
    case 490: return 256;
    case 610: return 512;
    default: return code >= 540 && code <= 590 ? 1024 : 0;
    }
}

int groupOfM(int code)
{
    switch (code) {
    case 0: case 10: case 20: case 300: return 1;
    case 30: case 40: case 50: return 2;
    case 60: return 4;
    case 70: case 80: case 90: return 8;
    default: return 0;
    }
}

int axisOf(char letter)
{
    return letter == 'X' ? FitNotes::X : letter == 'Y' ? FitNotes::Y : letter == 'Z' ? FitNotes::Z : 0;
}

// The first character that the controller takes out of the stream at any place, also in a
// comment, or that ends the line early. Candle sends those from 0x80 up as such bytes, or
// as a question mark. 0 if there is none
QChar controlIn(const QString &line)
{
    int length = line.length();
    while (length > 0 && (line[length - 1] == '\r' || line[length - 1] == '\n')) length--;
    for (int i = 0; i < length; i++) {
        const ushort c = line[i].unicode();
        if ((c < 0x20 && c != '\t') || c >= 0x7f || c == '?' || c == '!' || c == '~')
            return c ? line[i] : QChar(1);
    }
    return QChar(0);
}

// Grbl refuses a line with more characters, without spaces and comments
const int LONGESTLINE = 79;

// No motion mode: after G80. Before the program has said one it is -1
const int CANCELLED = -2;

// As Grbl reads it, without spaces: a comment ends at the first closing bracket
QString withoutComments(const QString &line)
{
    QString rest;
    rest.reserve(line.length());
    bool comment = false;
    for (const QChar c : line) {
        if (comment) comment = c != ')';
        else if (c == '(') comment = true;
        else if (c == ';') break;
        else if (!c.isSpace()) rest += c;
    }
    return rest;
}

// Whether that is nothing but words, from its start to its end. Only what is understood
// here is judged: there is no guessing about what a controller does with anything else, as
// one refuses what another one runs. Nothing, or brackets that close nothing, are no words
bool readWords(const QString &rest, QVector<QStringRef> *words)
{
    static const char LETTERS[] = "FGIJKLMNPRSTXYZ";

    const int length = rest.length();
    const auto isDigit = [&](int i) { return i < length && rest[i] >= '0' && rest[i] <= '9'; };
    int i = 0;
    while (i < length && rest[i] == ')') i++;
    if (i == length) return true;

    for (i = 0; i < length;) {
        const int start = i;
        const char letter = rest[i++].toUpper().toLatin1();
        if (!letter || !strchr(LETTERS, letter)) return false;
        if (i < length && (rest[i] == '-' || rest[i] == '+')) i++;
        int digits = 0;
        for (; isDigit(i); i++) digits++;
        if (i < length && rest[i] == '.') i++;
        for (; isDigit(i); i++) digits++;
        if (!digits) return false;
        words->append(rest.midRef(start, i - start));
    }
    return true;
}

// Those by which the parser would move, or go on in another way
QStringList placing(const QStringList &words)
{
    QStringList list;
    foreach (const QString &word, words) {
        const char letter = word.isEmpty() ? 0 : word.at(0).toUpper().toLatin1();
        if (letter && strchr("GXYZIJKR", letter)) list << letter + QString::number(word.mid(1).toDouble(), 'g', 12);
    }
    return list;
}

}

void FitNotes::setUnclear(const QString &word)
{
    if (!m_unclear.isEmpty()) return;
    m_unclear = word;
    m_unclearLine = m_line;
}

void FitNotes::startLine(const QString &line, const QStringList &words)
{
    m_line++;
    m_refused = false;
    m_words.clear();
    const QChar control = controlIn(line);
    if (control != QChar(0)) setUnclear(control.isPrint() ? QString(control) : QString(QChar(0)));

    const QString rest = withoutComments(line);
    QVector<QStringRef> read;
    const bool isRead = readWords(rest, &read);

    if (!isRead) {
        const bool system = QString("$[{#%").contains(rest[0]);
        setUnclear(!system && (line.contains('(') || line.contains(')')) ? "(" : rest);
    } else if (!read.isEmpty()) {
        if (rest.length() > LONGESTLINE) setUnclear(rest);
        // Nearly always the parser has the same words, as they are
        bool same = read.count() == words.count();
        for (int i = 0; same && i < read.count(); i++) same = read[i] == words[i] && read[i].at(0).isUpper();
        if (same) {
            m_words = words;
            return;
        }

        // What the controller reads decides. The parser takes some comments for words, and
        // some words for comments: if it has any others, nothing it does with them is trusted
        same = read.count() == words.count();
        for (int i = 0; i < read.count(); i++) {
            m_words << read[i].toString().toUpper();
            same = same && QString(m_words[i]).remove('+') == words[i].toUpper();
        }
        if (!same) setUnclear(line.contains('(') ? "(" : rest);
        return;
    }

    // Nothing moves, but the parser may
    m_refused = true;
    foreach (const QString &word, placing(words)) {
        if (axisOf(word.at(0).toLatin1())) m_unknown |= axisOf(word.at(0).toLatin1());
        // The parser would go on with that. Which straight line it is does not matter
        else if (word.startsWith('G') && ((word != "G0" && word != "G1") || m_motion >= 20)) setUnclear("(");
    }
}

void FitNotes::addLine(const QVector3D &place, int command)
{
    m_marks = NoMove;
    if (m_refused) return;

    int letters = 0, groups = 0, groupsM = 0;
    int given = 0;                          // axes
    double values[3] = { 0, 0, 0 };
    bool moved = false, machine = false, reference = false;
    int centre = 0;                         // axes for which it is given
    double centres[3] = { 0, 0, 0 };
    bool dwell = false;
    int motion = m_motion;
    QString firstAxis, radius, arcWord, timed, machineWord, toolChange;
    // Grbl's axis commands, of which a line may have one, and what a tool change must not lose
    QString motionWord, offsetWord;
    bool modal = false;

    foreach (const QString &word, m_words) {
        const char letter = word.at(0).toLatin1();
        const double value = word.mid(1).toDouble();
        // Only G and M may be there more than once
        if (letter != 'G' && letter != 'M') {
            if (letters & 1 << (letter - 'A')) setUnclear(word);
            letters |= 1 << (letter - 'A');
        }
        if (value < 0 && strchr("FGLMNPST", letter)) setUnclear(word);
        if ((letter == 'G' || letter == 'M') && (value > 999 || qAbs(value * 10 - qRound(value * 10)) > 1e-6)) {
            setUnclear(word);
            return;
        }

        if (const int axis = axisOf(letter)) {
            given |= axis;
            values[letter - 'X'] = value;
            if (firstAxis.isEmpty()) firstAxis = word;
        }
        if (letter == 'I' || letter == 'J' || letter == 'K') {
            centre |= 1 << (letter - 'I');
            centres[letter - 'I'] = value;
        }
        if (letter == 'R') radius = word;
        if (strchr("IJKR", letter)) arcWord = word;
        if (letter == 'L') setUnclear(word);
        if (letter == 'P') timed = word;
        if (letter == 'F') m_feed = value > 0;
        if (letter == 'F' || letter == 'G') modal = true;

        if (letter == 'M') {
            const int group = groupOfM(qRound(value * 10));
            if (groupsM & group) setUnclear(word);
            groupsM |= group;
            switch (qRound(value * 10)) {
            case 0: case 10: case 30: case 40: case 50: case 70: case 80: case 90:
                break;
            case 20: case 300:
                m_ended = true;
                break;
            case 60:
                m_changesTool = true;
                toolChange = word;
                break;
            default:                        // a macro, or it waits for something
                setUnclear(word);
            }
        }
        if (letter != 'G') continue;

        const int code = qRound(value * 10);
        if (!isKnown(code)) setUnclear(word);
        const int group = groupOf(code);
        if (groups & group) setUnclear(word);
        groups |= group;
        // The parser goes by the order of the words, the controller does not
        const bool mode = (code >= 170 && code <= 210) || code == 900 || code == 910;
        if (moved && mode) setUnclear(word);

        switch (code) {
        case 0: case 10: case 20: case 30:
            if (reference || !offsetWord.isEmpty()) setUnclear(word);
            moved = true;
            motionWord = word;
            motion = code;
            break;
        case 40:
            dwell = true;
            break;
        case 170: case 180: case 190:
            m_planeTold = true;
            m_plane = code;
            break;
        case 200: case 210:
            // The parser keeps the numbers: what was 10 mm is 10 inches then
            if (m_metric != (code == 210)) m_unknown = AllAxes;
            m_metric = code == 210;
            m_unitsTold = true;
            break;
        case 280: case 300: case 530:
            if (code != 530 && (moved || !offsetWord.isEmpty())) setUnclear(word);
            machine = true;
            reference = code != 530;
            machineWord = word;
            break;
        case 281: case 301:
            if (given) setUnclear(word);
            break;
        case 490:
            if (moved || reference) setUnclear(word);
            offsetWord = word;
            if (!m_toolOffsetLine) m_toolOffsetLine = m_line;
            break;
        case 540: case 550: case 560: case 570: case 580: case 590: {
            int &line = m_systemLines[(code - 540) / 10];
            if (!line) line = m_line;
            break;
        }
        case 800:
            motion = CANCELLED;
            break;
        case 900: case 910:
            m_absolute = code == 900;
            m_distanceTold = true;
            break;
        }
    }
    m_motion = motion;

    // A place without a mode goes on in the last one. That needs a feed, and so does the mode alone
    if (motion >= 10 && (moved || (given && !reference)) && !m_feed) setUnclear(moved ? motionWord : firstAxis);
    if (dwell && timed.isEmpty()) setUnclear("G4");
    if (moved && motion >= 20 && !given) setUnclear(motionWord);
    if (!offsetWord.isEmpty() && given) setUnclear(firstAxis);
    // Without a tool change the controller may refuse all of the line
    if (!toolChange.isEmpty() && modal) setUnclear(toolChange);

    const bool arc = !machine && motion >= 20 && (given || centre || !radius.isEmpty());
    // Words that nothing in the line is for
    if (!arc && !arcWord.isEmpty()) setUnclear(arcWord);
    if (!timed.isEmpty() && !dwell) setUnclear(timed);

    if (given || arc) {
        if (dwell) setUnclear(firstAxis.isEmpty() ? "G4" : firstAxis);
        if (m_ended) setUnclear("M30");
        if (!toolChange.isEmpty()) setUnclear(toolChange);
    }

    if (machine) {
        if (!reference && (motion >= 20 || motion == CANCELLED)) setUnclear(machineWord);
        if (given && motion == CANCELLED) setUnclear(firstAxis);
        for (int axis = 0; axis < 3; axis++) {
            if (!(given & 1 << axis)) continue;
            double value = values[axis];
            // G53 is always absolute. The others go to the place that is named, and from
            // there to one that is stored in the controller and not known here
            if (reference && !m_distanceTold) m_assumptions |= Absolute;
            if (reference && !m_absolute) {
                if (value == 0) continue;       // on the way from where it is
                if (m_unknown & 1 << axis) setUnclear("G91");
                value += place[axis];
            }
            if (value != 0 && !m_unitsTold) m_assumptions |= Metric;
            m_targets.append({ axis, float(m_metric ? value : value * 25.4), !reference, command });
        }
        m_unknown |= given || !reference ? given : int(AllAxes);
    } else if (given || arc) {
        // The parser moves only after a G0 to G3, the controller goes on with the last
        if (motion < 0) setUnclear(firstAxis);

        if (given && !m_unitsTold) m_assumptions |= Metric;
        if (given && !m_distanceTold) m_assumptions |= Absolute;

        if (arc) {
            if (!m_planeTold) m_assumptions |= PlaneXY;
            const int plane = m_plane == 170 ? X | Y : m_plane == 180 ? X | Z : Y | Z;
            const QString word = QString("G%1").arg(motion / 10);
            // Where an arc goes depends on where it starts
            if (m_unknown & plane) setUnclear(word);

            // Where the controller refuses an arc, the next lines start from another place.
            // It does if no axis of the plane is named, also for a full circle
            if (!(given & plane)) setUnclear(word);
            const double unit = m_metric ? 1 : 25.4;
            double way[3] = { 0, 0, 0 };
            for (int axis = 0; axis < 3; axis++)
                if (given & plane & 1 << axis) way[axis] = (values[axis] - (m_absolute ? place[axis] : 0)) * unit;
            if (!radius.isEmpty()) {
                const double chord = hypot(way[0], way[1]), diameter = 2 * radius.mid(1).toDouble() * unit;
                // Whether a half circle is a little too long is up to the controller. It
                // refuses one that is clearly so, and one that goes nowhere
                if (centre || m_plane != 170 || diameter <= 0 || chord == 0 || chord > diameter + 0.01)
                    setUnclear(radius);
            } else {
                if (!centre || centre & ~plane) setUnclear(word);
                double before = 0, after = 0;
                for (int axis = 0; axis < 3; axis++) {
                    before = hypot(before, centres[axis] * unit);
                    after = hypot(after, way[axis] - centres[axis] * unit);
                }
                // The limits are Grbl's
                const double error = qAbs(after - before);
                if (error > 0.005 && (error > 0.5 || error > 0.001 * before)) setUnclear(word);
            }
        }
        if (!m_absolute && given & m_unknown) setUnclear("G91");
        m_marks = FromUnknown * m_unknown | (arc && !radius.isEmpty() ? ByRadius : 0);
        if (m_absolute) m_unknown &= ~given;
        m_moves++;
    }

    if (!toolChange.isEmpty()) m_unknown = AllAxes;
}

void FitNotes::withoutPoint(int command)
{
    for (int i = m_targets.count() - 1; i >= 0 && m_targets[i].command == command; i--) m_targets[i].command = -1;
}

bool FitNotes::isHarmless(const QString &line, const QString &system)
{
    static const QRegularExpression harmless("^([MSFTNP]\\d+(\\.\\d*)?|G0*(4|17|21|40|80|90|94))$");

    // Something for the controller itself, or for a script
    if (line.contains(QRegularExpression("[$\\[{#%]"))) return false;

    const QString rest = withoutComments(line);
    QVector<QStringRef> words;
    if (controlIn(line) != QChar(0) || !readWords(rest, &words)) return false;

    foreach (const QStringRef &ref, words) {
        const QString word = ref.toString().toUpper();
        if (word == system) continue;
        if (!word.contains(harmless)) return false;
        const int code = word.mid(1).toInt();
        if (word.startsWith('M') && (code == 2 || code == 30 || code == 98 || code == 99)) return false;
    }
    return true;
}
