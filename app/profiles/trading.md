# Profile: trading – forex, stocks, crypto, options, investing

## SETTINGS
match: forex, fx, trading, trader, trade, stocks, stock, equities, crypto, bitcoin, options, futures, commodities, investing, investment, markets, finance, technical, price
kinds: term, concept, indicator, pattern, strategy, rule, risk, calculation, psychology, procedure, mistake, warning
verify: none
docs: none
example: a worked calculation with real numbers (pip value, position size, risk-reward, margin) or a concrete trade setup (market, timeframe, entry, stop-loss, take-profit, size, why) as {"lang": "text", "code": "…"}
keys: term "pip", "spread", "leverage" · indicator "indicator: rsi", "indicator: macd" · pattern "pattern: head and shoulders" · strategy "strategy: london breakout" · rule "rule: risk max 1-2% per trade" · calculation "calc: position size" · concept "concept: market structure" · mistake "mistake: moving the stop-loss" · psychology "psych: revenge trading"
questions: What exactly is defined or measured, and how is it calculated? What are the entry, exit, stop-loss and position-size rules? In which market conditions does it work, when does it fail? What is the risk, and what does the book NOT prove?

## RULES
- Knowledge here = definitions, how indicators are calculated and read, chart patterns with their confirmation and
  failure, complete strategy rules (entry, exit, stop, target, size, timeframe, market condition), risk and money
  management, order types, market mechanics, trading psychology, common mistakes.
- A strategy is only complete with its exit and risk rules; if the book leaves them out, say so in the answer.
- Claims of profit, win rate or "always works" are not facts: keep them only with the condition and the source of
  evidence the book gives, otherwise mark them as the author's claim.
- No advice to buy or sell anything. Numbers in examples must be internally consistent.

## ROLE: EXTRACTOR
- For an indicator: formula / inputs (default periods), what it shows, typical signals, its main weakness.
- For a pattern: how it looks, what confirms it, where the target and the stop usually go, how it fails.
- For a strategy: one item for the whole rule set, plus items for rules that are useful on their own.
- Put calculations into the example with real numbers (e.g. EUR/USD, 0.5 lot, 20-pip stop).
- Statistics tables (e.g. Bulkowski's pattern statistics): ONE item per pattern with its most useful numbers (failure
  rate, average move, best conditions, bull vs bear market) – not one item per table row or per statistic.
- Skip general programming and tool setup (installing Python, Jupyter, numpy/pandas basics, SSL, IDEs). Keep code
  only when it is trading knowledge itself: an indicator calculation, a backtest rule, an order or risk function.

## ROLE: REVIEWER
- Check formulas and the arithmetic of every example (pip value, lot size, margin, risk-reward).
- Flag guaranteed-profit or win-rate claims without evidence, and strategies without a stop-loss or risk rule.
- Flag outdated market facts (trading hours, regulation limits such as maximum leverage, broker practices).

## ROLE: CARDMAKER
- Calculation items: one card with the formula (cloze), one with a worked number example.
- Strategy items: separate cards for entry, exit/stop and the market condition.
