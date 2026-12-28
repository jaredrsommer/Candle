// This file is a part of "Candle" application.

#ifndef SHOPQUESTIONS_H
#define SHOPQUESTIONS_H

#include <functional>
#include <QEventLoop>
#include <QList>

// Questions about the job that runs, in place of message boxes. The code that asks waits
// for the answer in an event loop, as it does for a message box, but nothing is blocked
// meanwhile: Stop works, and everything else that ends the job ends the question.
//
// A line that was sent before the first question may raise another one inside its loop.
class ShopQuestions
{
public:
    enum Kind { None, Error, ToolCommands };
    // Of a question that nobody answered. All other answers are positive
    enum End { Stopped = -1, ViewSwitched = -2 };

    // Calls shown() when it can be answered
    int ask(Kind kind, const std::function<void()> &shown);
    void answer(Kind kind, int answer);
    void endAll(End end);
    // The one to be answered next: an error comes first, whichever was asked first
    Kind current() const;

private:
    struct Question
    {
        Kind kind;
        int answer = 0;         // 0: not yet
        QEventLoop loop;
    };

    QList<Question*> m_questions;
};

#endif // SHOPQUESTIONS_H
