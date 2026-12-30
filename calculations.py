from dataclasses import dataclass

BUCKETS = [
    "Income",
    "Daily Expense",
    "Monthly Expense",
    "Must-Have Experience",
    "Savings",
    "Investment",
]

@dataclass
class LedgerSummary:
    income: float
    daily_expense: float
    monthly_expense: float
    experiences: float
    savings: float
    investments: float

    @property
    def total_outflows(self) -> float:
        return self.daily_expense + self.monthly_expense + self.experiences

    @property
    def net_cashflow(self) -> float:
        return self.income - self.total_outflows
