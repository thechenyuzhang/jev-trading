"""Offline ledger checks with synthetic balances. No orders or model requests."""
import unittest

from jev_trading.paper import Book, Portfolio


class MarkTests(unittest.TestCase):
    def test_invalid_mark_keeps_last_good_quote(self):
        book = Book(cash=0, position=2)
        portfolio = Portfolio(cash=0, positions={"demo": 2})
        self.assertEqual(book.equity(50), 100)
        self.assertEqual(portfolio.equity({"demo": 50}), 100)
        for bad in [0, -1, None, float("nan"), float("inf"), "missing", True]:
            with self.subTest(bad=bad):
                self.assertEqual(book.equity(bad), 100)
                self.assertEqual(portfolio.equity({"demo": bad}), 100)
        self.assertEqual(portfolio.equity({"demo": 51}), 102)

    def test_unknown_symbol_uses_its_own_cost_basis(self):
        portfolio = Portfolio(cash=0, positions={"a": 2, "b": 1}, avg_entry={"b": 4})
        self.assertEqual(portfolio.equity({"a": 50, "b": float("inf")}), 104)

    def test_exit_cost_is_counted_once_per_snapshot(self):
        portfolio = Portfolio(
            positions={"demo": 2}, avg_entry={"demo": 49},
            cost_bps={"example": 10}, costs_usd={"example": 0.10},
        )
        for _ in range(2):
            self.assertAlmostEqual(portfolio.net_pnl({"demo": 50})["example"], 1.80)
        self.assertEqual(portfolio.costs_usd, {"example": 0.10})


if __name__ == "__main__":
    unittest.main()
