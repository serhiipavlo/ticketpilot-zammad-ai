"""End-to-end orchestration used by both the CLI and the tests."""

from .customers import gen_customers, gen_operators, gen_products
from .kb import gen_kb
from .ops import gen_ops
from .pilot import gen_pilot
from .tickets import gen_tickets


def generate_all(cfg):
    customers, orders = gen_customers(cfg)
    kb_rows = gen_kb(cfg)
    operators = gen_operators()

    base_t, base_g = gen_tickets(cfg, "baseline", customers, orders)
    pil_t, pil_g = gen_tickets(cfg, "pilot", customers, orders)

    assign, drafts, actions, assist, sysroute = gen_pilot(cfg, pil_t, pil_g, orders, customers)
    base_ops = gen_ops(cfg, "baseline", base_t, base_g)
    pil_ops = gen_ops(cfg, "pilot", pil_t, pil_g, assign=assign, assist=assist,
                      sysroute=sysroute)

    return {
        "reference/customers.jsonl": customers,
        "reference/orders.jsonl": orders,
        "reference/products.jsonl": gen_products(),
        "reference/operators.jsonl": operators,
        "reference/kb_articles.jsonl": kb_rows,
        "baseline/tickets.jsonl": base_t,
        "baseline/gold_labels.jsonl": base_g,
        "baseline/ops_log.jsonl": base_ops,
        "pilot/tickets.jsonl": pil_t,
        "pilot/gold_labels.jsonl": pil_g,
        "pilot/drafts.jsonl": drafts,
        "pilot/operator_actions.jsonl": actions,
        "pilot/ops_log.jsonl": pil_ops,
    }
