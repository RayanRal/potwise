# Potwise

Personal spending tracker and budget planner that runs locally.

It answers three questions: where does my salary go, is this month different from a usual one, and is what I own growing? Your data stays on your computer.

## Start

You need [uv](https://docs.astral.sh/uv/getting-started/installation/). In this folder, run:

```bash
uv run potwise serve
```

Then open http://127.0.0.1:8000.

## Your first month

1. **Import.** Download statements from your bank and add them on the **Import** page, several at once if you like. If it can't tell which account a file is from, it asks.
2. **Review.** Common shops are sorted for you. Pick a category for the rest, and Potwise remembers it for next time. Make sure your pay is in **Salary**, because every target is a share of it.
3. **Month.** See how full each pot is and what is left.

Import three or more earlier months too, and Month will also show what changed against a usual one.

Supported files: OFX, QIF, CSV from HSBC UK and Amex, and PDF statements from Revolut and HSBC UK credit cards.

## Every month

- Import the new statements. Overlapping dates are fine: what is already there is skipped.
- Sort what is left in **Review**.
- Add a snapshot on the **Investments** page.

## How it works

- **Pots.** Your salary is split into Essentials (50%), Leisure (30%) and Investments (20%). The first two are limits, the last is a goal. Change them in **Settings**.
- **Transfers** between your own accounts are not considered spending. Import both accounts and such transactions will be skipped.
- **One-offs**, such as a tax bill, can be hidden so they don't distort a month. Open any transaction to mark it, change its category, split it or spread it over several months.
- **Snapshots** are what your savings, investments and pension are worth on a day. Add each investment account (or particular share), then enter the amounts every month (or however often you want). From the second snapshot on, you see how much of the change is money you added and how much is growth.
- **Still to pay.** Add an upcoming payment on the Month page, and it is taken off what is left. Monthly ones, such as rent, are added once: Potwise can find them in your statements, and ticks them off each time you import.
- **Risk target.** Say how you want to split your investments between low, medium and high risk, and see how far you are from it.

## Your data

Everything is in one file, stored locally:

- macOS: `~/Library/Application Support/Potwise/potwise.db`
- Windows: `%LOCALAPPDATA%\Potwise\potwise.db`
- Linux: `~/.local/share/potwise/potwise.db`
