# ─────────────────────────────────────────────────────────────────────────────
# Apache 2.0 License (DeFiPy)
# ─────────────────────────────────────────────────────────────────────────────
# Copyright 2023–2025 Ian Moore
# Email: defipy.devs@gmail.com
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License

import sys, os, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)).split('/python/')[0])

from python.prod.erc import ERC20
from python.prod.vault import BalancerVault
from python.prod.cwpt.factory import BalancerFactory
from python.prod.utils.data import BalancerExchangeData
from python.prod.process.join import Join
from python.prod.process.swap import Swap
from python.prod.enums import Proc
from python.prod.quote import CWPQuote

USER = 'user0'


def setup_balancer_lp(fee=None):
    eth = ERC20("ETH", "0x01")
    eth.deposit(USER, 10)
    dai = ERC20("DAI", "0x02")
    dai.deposit(USER, 10000)

    vault = BalancerVault()
    vault.add_token(eth, 0.5)
    vault.add_token(dai, 0.5)

    factory = BalancerFactory("Balancer factory", "0x3")
    exch_data = BalancerExchangeData(vault=vault, symbol="BPT", address="0x011", fee=fee)
    lp = factory.deploy(exch_data)
    Join().apply(lp, USER, 100)
    return lp, eth, dai


class TestSwap(unittest.TestCase):

    def setUp(self):
        self.lp, self.eth, self.dai = setup_balancer_lp()

    def test_swap_exact_in_eth_for_dai(self):
        out = Swap().apply(self.lp, self.eth, self.dai, USER, 1)
        self.assertIsInstance(out, dict)
        self.assertGreater(out['tkn_out_amt'], 0)

    def test_swap_exact_in_eth_reserve_increases(self):
        eth_before = self.lp.get_reserve(self.eth)
        Swap().apply(self.lp, self.eth, self.dai, USER, 1)
        self.assertGreater(self.lp.get_reserve(self.eth), eth_before)

    def test_swap_exact_in_dai_reserve_decreases(self):
        dai_before = self.lp.get_reserve(self.dai)
        Swap().apply(self.lp, self.eth, self.dai, USER, 1)
        self.assertLess(self.lp.get_reserve(self.dai), dai_before)

    def test_swap_exact_in_fee_positive(self):
        out = Swap().apply(self.lp, self.eth, self.dai, USER, 1)
        self.assertGreater(out['tkn_in_fee'], 0)

    def test_swap_exact_out_dai_for_eth(self):
        out = Swap(kind=Proc.SWAPIN).apply(self.lp, self.dai, self.eth, USER, 0.5)
        self.assertIsInstance(out, dict)
        self.assertGreater(out['tkn_in_amt'], 0)

    def test_swap_exact_out_moves_reserves(self):
        # The pool pays out exactly what was asked for and takes in the quote.
        eth0, dai0 = self.lp.get_reserve(self.eth), self.lp.get_reserve(self.dai)
        out = Swap(kind=Proc.SWAPIN).apply(self.lp, self.dai, self.eth, USER, 0.5)
        self.assertAlmostEqual(self.lp.get_reserve(self.eth), eth0 - 0.5)
        self.assertAlmostEqual(self.lp.get_reserve(self.dai), dai0 + out['tkn_in_amt'])
        self.assertGreater(self.lp.tkn_fees['DAI'], 0)
        self.assertNotIn('ETH', self.lp.tkn_fees)

    def test_swap_exact_out_matches_swap_exact_in(self):
        # Paying in the quoted amount on a fresh pool gives the same trade.
        out = Swap(kind=Proc.SWAPIN).apply(self.lp, self.dai, self.eth, USER, 0.5)
        lp2, eth2, dai2 = setup_balancer_lp()
        back = Swap().apply(lp2, dai2, eth2, USER, out['tkn_in_amt'])
        self.assertAlmostEqual(back['tkn_out_amt'], 0.5)
        self.assertAlmostEqual(lp2.get_reserve(dai2), self.lp.get_reserve(self.dai))
        self.assertAlmostEqual(lp2.get_reserve(eth2), self.lp.get_reserve(self.eth))

    def test_swap_price_impact(self):
        out_small = Swap().apply(self.lp, self.eth, self.dai, USER, 0.1)
        ratio_small = out_small['tkn_out_amt'] / 0.1

        lp2, eth2, dai2 = setup_balancer_lp()
        out_large = Swap().apply(lp2, eth2, dai2, USER, 5)
        ratio_large = out_large['tkn_out_amt'] / 5

        self.assertGreater(ratio_small, ratio_large)

    def test_get_price(self):
        price = self.lp.get_price(self.eth, self.dai)
        self.assertGreater(price, 0)



class TestSwapFee(unittest.TestCase):

    def test_default_fee_is_unchanged(self):
        lp, eth, dai = setup_balancer_lp()
        self.assertEqual(lp.fee, 0.0025)
        out = Swap().apply(lp, eth, dai, USER, 1)
        self.assertAlmostEqual(out['tkn_out_amt'], 10000 * (1 - 10 / (10 + 0.9975)), places=8)

    def test_swap_uses_the_pool_fee(self):
        # 50/50 pool: out = B_out * (1 - B_in / (B_in + in * (1 - fee)))
        for fee in (0, 0.0001, 0.003, 0.1):
            lp, eth, dai = setup_balancer_lp(fee)
            out = Swap().apply(lp, eth, dai, USER, 1)
            self.assertAlmostEqual(out['tkn_out_amt'], 10000 * (1 - 10 / (10 + 1 - fee)), places=8)
            self.assertAlmostEqual(out['tkn_in_fee'], fee, places=12)

    def test_swap_exact_out_uses_the_pool_fee(self):
        # 50/50 pool: in = B_in * (B_out / (B_out - out) - 1) / (1 - fee)
        for fee in (0, 0.003, 0.1):
            lp, eth, dai = setup_balancer_lp(fee)
            out = Swap(kind=Proc.SWAPIN).apply(lp, dai, eth, USER, 0.5)
            self.assertAlmostEqual(out['tkn_in_amt'], 10000 * (10 / 9.5 - 1) / (1 - fee), places=8)

    def test_price_and_share_quotes_use_the_pool_fee(self):
        lp, eth, dai = setup_balancer_lp(0.01)
        self.assertAlmostEqual(lp.get_price(eth, dai), (10 / 10000) / 0.99, places=12)
        # Half of a single-token exit is charged the fee in a 50/50 pool.
        out = CWPQuote().get_amount_from_shares(lp, eth, lp.pool_shares * 0.1)
        self.assertAlmostEqual(out, 10 * (1 - 0.9 ** 2) * (1 - 0.5 * 0.01), places=10)

    def test_fee_must_be_a_fraction(self):
        for fee in (-0.1, 1, 30):
            with self.assertRaises(ValueError):
                setup_balancer_lp(fee)


class TestSingleTokenFee(unittest.TestCase):

    # A single-token join or exit in a 50/50 pool is half a swap, so half the amount is charged 
    # the fee. Shares follow the square root of the token balance. The pool holds 10 ETH and 
    # has 100 shares.

    def for_each_fee(self):
        for fee in (0, 0.0001, 0.01, 0.1):
            lp, eth, _ = setup_balancer_lp(fee)
            yield lp, eth, 1 - fee / 2

    def test_join_with_a_token_amount(self):
        for lp, eth, kept in self.for_each_fee():
            out = lp.join_swap_extern_amount_in(1, eth, USER)
            self.assertAlmostEqual(out['shares_in_amt'], 100 * ((1 + kept / 10) ** 0.5 - 1), places=10)

    def test_join_for_a_share_amount(self):
        for lp, eth, kept in self.for_each_fee():
            out = lp.join_swap_pool_amount_out(5, eth, USER)
            self.assertAlmostEqual(out['tkn_in_amt'], 10 * (1.05 ** 2 - 1) / kept, places=10)

    def test_exit_for_a_token_amount(self):
        for lp, eth, kept in self.for_each_fee():
            out = lp.exit_swap_extern_amount_out(1, eth, USER)
            self.assertAlmostEqual(out['shares_out_amt'], 100 * (1 - (1 - 1 / kept / 10) ** 0.5), places=10)

    def test_exit_with_a_share_amount(self):
        for lp, eth, kept in self.for_each_fee():
            out = lp.exit_swap_pool_amount_in(5, eth, USER)
            self.assertAlmostEqual(out['tkn_out_amt'], 10 * (1 - 0.95 ** 2) * kept, places=10)

    def test_quote_shares_for_a_token_amount(self):
        for lp, eth, kept in self.for_each_fee():
            out = CWPQuote().get_shares_from_amount(lp, eth, 1)
            self.assertAlmostEqual(out, 100 * (1 - (1 - 1 / kept / 10) ** 0.5), places=10)


if __name__ == '__main__':
    unittest.main()
