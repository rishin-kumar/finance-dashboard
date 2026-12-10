# Copyright 2026 Rishin Kumar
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
# limitations under the License.

"""Category taxonomy and the built-in categorization rules.

Categories are stored as ``"Group > Name"`` strings. Users can add custom
categories and sub-categories (``"Group > Name > Sub"``) at any time; the
engine treats anything that starts with an expense group as an expense.
"""
from __future__ import annotations

# Transaction kinds. Only EXPENSE (and REFUND, which offsets expenses) count
# toward spending. TRANSFER and SAVINGS never count as spending; this is what
# prevents double-counting credit-card payments and moves between accounts.
EXPENSE = 'expense'
INCOME = 'income'
TRANSFER = 'transfer'
SAVINGS = 'savings'            # contributions to investment / retirement accounts
REFUND = 'refund'              # refunds and chargebacks: offset the original category
REIMBURSEMENT = 'reimbursement'
KINDS = (EXPENSE, INCOME, TRANSFER, SAVINGS, REFUND, REIMBURSEMENT)

UNCATEGORIZED = 'Uncategorized > Uncategorized'
CC_PAYMENT = 'Financial Commitments > Credit card payments'
INTERNAL_TRANSFER = 'Transfers > Between my accounts'
INVESTMENT_CONTRIB = 'Financial Commitments > Investment contributions'
RETIREMENT_CONTRIB = 'Financial Commitments > Retirement contributions'
CASH_WITHDRAWAL = 'Cash > ATM and cash withdrawals'
REFUND_CATEGORY = 'Refunds > Refunds and chargebacks'
REIMBURSEMENT_CATEGORY = 'Income > Reimbursements'

EXPENSE_GROUPS: dict[str, list[str]] = {
    'Housing': ['Mortgage or rent', 'Property taxes', 'Homeowners insurance', 'HOA fees', 'Utilities',
                'Maintenance and repairs'],
    'Transportation': ['Car payments', 'Fuel', 'Insurance', 'Maintenance', 'Tolls and parking', 'Public transportation'],
    'Food and Dining': ['Groceries', 'Restaurants', 'Takeout and delivery', 'Coffee and beverages'],
    'Family and Lifestyle': ['Education and tuition', 'Travel and vacations', 'Entertainment', 'Shopping', 'Clothing',
                             'Personal care', 'Subscriptions'],
    'Healthcare': ['Medical expenses', 'Insurance premiums', 'Dental and vision', 'Prescriptions',
                   'Out-of-pocket expenses'],
    'Financial Commitments': ['Loan payments', 'Insurance premiums', 'Charitable contributions', 'Bank fees and interest'],
    'Cash': ['ATM and cash withdrawals'],
    'Other': ['Gifts', 'Taxes', 'Miscellaneous'],
}

INCOME_CATEGORIES = [
    'Income > Primary employment', 'Income > Spouse employment', 'Income > Bonuses and incentives',
    'Income > Rental income', 'Income > Dividends and interest', 'Income > Capital gains',
    'Income > Business income', 'Income > Pension and Social Security', 'Income > Other income',
    REIMBURSEMENT_CATEGORY,
]

# Categories whose kind is fixed regardless of amount sign.
NON_SPENDING_CATEGORIES = {
    CC_PAYMENT: TRANSFER,
    INTERNAL_TRANSFER: TRANSFER,
    INVESTMENT_CONTRIB: SAVINGS,
    RETIREMENT_CONTRIB: SAVINGS,
}

# Essential (non-discretionary) categories: used for emergency-fund sizing,
# disposable income, and job-loss preparedness.
ESSENTIAL_CATEGORIES = {
    'Housing > Mortgage or rent', 'Housing > Property taxes', 'Housing > Homeowners insurance', 'Housing > HOA fees',
    'Housing > Utilities', 'Transportation > Car payments', 'Transportation > Fuel', 'Transportation > Insurance',
    'Transportation > Public transportation', 'Food and Dining > Groceries', 'Healthcare > Medical expenses',
    'Healthcare > Insurance premiums', 'Healthcare > Prescriptions', 'Financial Commitments > Loan payments',
    'Financial Commitments > Insurance premiums', 'Family and Lifestyle > Education and tuition',
}

# Categories often worth trimming: the advisor and action plan look here first.
DISCRETIONARY_CATEGORIES = {
    'Food and Dining > Restaurants', 'Food and Dining > Takeout and delivery', 'Food and Dining > Coffee and beverages',
    'Family and Lifestyle > Entertainment', 'Family and Lifestyle > Shopping', 'Family and Lifestyle > Clothing',
    'Family and Lifestyle > Subscriptions', 'Family and Lifestyle > Travel and vacations',
    'Family and Lifestyle > Personal care',
}


def all_expense_categories() -> list[str]:
    return [f'{group} > {name}' for group, names in EXPENSE_GROUPS.items() for name in names]


def default_categories() -> list[str]:
    return all_expense_categories() + INCOME_CATEGORIES + [
        CC_PAYMENT, INTERNAL_TRANSFER, INVESTMENT_CONTRIB, RETIREMENT_CONTRIB, REFUND_CATEGORY, UNCATEGORIZED,
    ]


def group_of(category: str) -> str:
    return category.split(' > ')[0]


def is_expense_category(category: str) -> bool:
    if category == UNCATEGORIZED:
        return True
    return group_of(category) in EXPENSE_GROUPS and category not in NON_SPENDING_CATEGORIES


def is_essential(category: str) -> bool:
    # Sub-categories inherit the parent's essential flag.
    parts = category.split(' > ')
    return ' > '.join(parts[:2]) in ESSENTIAL_CATEGORIES


# Ordered keyword rules: (category, keywords). First match wins, so the more
# specific patterns come first. Matching is on the normalized merchant/description
# (upper-case, punctuation removed). Users override these by re-categorizing;
# the engine then learns a merchant rule (see categorize.py).
KEYWORD_RULES: list[tuple[str, tuple[str, ...]]] = [
    (CC_PAYMENT, ('AUTOPAY PAYMENT', 'PAYMENT THANK YOU', 'ONLINE PAYMENT THANK', 'CARDMEMBER SERV', 'CREDIT CARD PAYMENT',
                  'AMEX EPAYMENT', 'CHASE CREDIT CRD', 'CITI CARD ONLINE', 'CAPITAL ONE MOBILE PMT', 'DISCOVER E PAYMENT',
                  'PAYMENT RECEIVED', 'AUTOMATIC PAYMENT', 'MOBILE PAYMENT THANK', 'CRD EPAY', 'CARD PAYMENT',
                  'CARD ONLINE PAYMENT', 'CARD AUTOPAY')),
    (RETIREMENT_CONTRIB, ('IRA CONTRIB', 'ROTH CONTRIB', '401K CONTRIB', 'HSA CONTRIB')),
    (INVESTMENT_CONTRIB, ('529 PLAN', 'COLLEGE SAVINGS PLAN', 'VANGUARD BUY', 'FIDELITY INVEST', 'SCHWAB BROKERAGE', 'BROKERAGE TRANSFER', 'ROBINHOOD',
                          'BETTERMENT', 'WEALTHFRONT', 'ETRADE', 'E TRADE', 'MONEYLINE')),
    (INTERNAL_TRANSFER, ('ONLINE TRANSFER', 'TRANSFER TO', 'TRANSFER FROM', 'XFER', 'INTERNAL TRANSFER', 'FUNDS TRANSFER',
                         'SAVINGS TRANSFER', 'TRANSFER SAV', 'TRANSFER CHK')),
    (CASH_WITHDRAWAL, ('ATM WITHDRAWAL', 'ATM W D', 'ATM CASH', 'CASH WITHDRAWAL', 'NON CHASE ATM', 'ATM ')),
    ('Income > Bonuses and incentives', ('BONUS',)),
    ('Income > Primary employment', ('PAYROLL', 'DIRECT DEP', 'DIR DEP', 'SALARY', 'ADP ', 'GUSTO', 'PAYCHEX')),
    ('Income > Dividends and interest', ('INTEREST PAID', 'INTEREST EARNED', 'DIVIDEND', 'INT EARNED', 'INTEREST PAYMENT')),
    ('Income > Pension and Social Security', ('SSA TREAS', 'SOC SEC', 'PENSION', 'SSI TREAS')),
    ('Income > Rental income', ('RENT RECEIVED', 'TENANT', 'AIRBNB PAYOUT')),
    ('Housing > Mortgage or rent', ('MORTGAGE', 'MTG PMT', 'HOME LOAN', 'RENT PAYMENT', 'APARTMENT', 'PROPERTY MGMT',
                                    'ROCKET MORTGAGE', 'MR COOPER', 'LOANCARE')),
    ('Housing > Property taxes', ('PROPERTY TAX', 'COUNTY TAX', 'TAX COLLECTOR', 'TREASURER')),
    ('Housing > Homeowners insurance', ('HOMEOWNERS INS', 'HOME INSURANCE', 'LEMONADE', 'HIPPO INS')),
    ('Housing > HOA fees', ('HOA', 'HOMEOWNERS ASSOC', 'COMMUNITY ASSOC')),
    ('Housing > Utilities', ('ELECTRIC', 'POWER', 'GAS CO', 'WATER', 'SEWER', 'COMCAST', 'XFINITY', 'VERIZON', 'AT T',
                             'T MOBILE', 'SPECTRUM', 'PG E', 'CON ED', 'DUKE ENERGY', 'NATIONAL GRID', 'EVERSOURCE',
                             'INTERNET', 'UTILITY', 'WASTE MGMT', 'FIOS')),
    ('Housing > Maintenance and repairs', ('HOME DEPOT', 'LOWES', 'LOWE S', 'ACE HARDWARE', 'PLUMB', 'HVAC', 'ROOFING',
                                           'HANDYMAN', 'PEST CONTROL', 'LANDSCAP', 'MENARDS')),
    ('Transportation > Car payments', ('AUTO LOAN', 'TOYOTA FIN', 'HONDA FIN', 'FORD CREDIT', 'GM FINANCIAL',
                                       'ALLY AUTO', 'CAR PAYMENT', 'TESLA FIN', 'AUTO PAYMENT')),
    ('Transportation > Fuel', ('SHELL', 'EXXON', 'CHEVRON', 'MOBIL', 'BP ', 'SUNOCO', 'MARATHON', 'SPEEDWAY', 'WAWA',
                               'CIRCLE K', 'VALERO', 'CITGO', 'QUIKTRIP', 'GAS STATION', 'FUEL', 'COSTCO GAS', 'TESLA SUPERCHARGER')),
    ('Transportation > Insurance', ('GEICO', 'PROGRESSIVE', 'STATE FARM', 'ALLSTATE', 'AUTO INS', 'LIBERTY MUTUAL')),
    ('Transportation > Maintenance', ('JIFFY LUBE', 'AUTOZONE', 'PEP BOYS', 'FIRESTONE', 'TIRE', 'CAR WASH', 'MIDAS',
                                      'VALVOLINE', 'AUTO REPAIR', 'MEINEKE', 'DMV')),
    ('Transportation > Tolls and parking', ('E ZPASS', 'EZPASS', 'TOLL', 'PARKING', 'PARKMOBILE', 'SPOTHERO', 'FASTRAK',
                                            'SUNPASS')),
    ('Transportation > Public transportation', ('MTA', 'METRO', 'TRANSIT', 'UBER TRIP', 'LYFT', 'AMTRAK', 'CLIPPER',
                                                'BART', 'UBER RIDE')),
    ('Food and Dining > Takeout and delivery', ('DOORDASH', 'UBER EATS', 'UBEREATS', 'GRUBHUB', 'POSTMATES', 'SEAMLESS',
                                                'CAVIAR', 'INSTACART DELIVERY')),
    ('Food and Dining > Coffee and beverages', ('STARBUCKS', 'DUNKIN', 'PEETS', 'COFFEE', 'CAFE', 'TEA ', 'BOBA',
                                                'DUTCH BROS', 'BLUE BOTTLE')),
    ('Food and Dining > Groceries', ('WHOLE FOODS', 'TRADER JOE', 'SAFEWAY', 'KROGER', 'PUBLIX', 'ALDI', 'WEGMANS',
                                     'COSTCO', 'SAM S CLUB', 'HEB ', 'H E B', 'SPROUTS', 'GROCERY', 'MARKET', 'FOOD LION',
                                     'STOP SHOP', 'GIANT', 'HARRIS TEETER', 'ALBERTSONS', 'MEIJER', 'INSTACART', 'SHOPRITE')),
    ('Food and Dining > Restaurants', ('RESTAURANT', 'GRILL', 'PIZZA', 'SUSHI', 'TACO', 'BURGER', 'CHIPOTLE', 'MCDONALD',
                                       'WENDY', 'CHICK FIL', 'PANERA', 'OLIVE GARDEN', 'CHEESECAKE', 'DINER', 'BISTRO',
                                       'KITCHEN', 'TST ', 'SQ ', 'STEAKHOUSE', 'BBQ', 'RAMEN', 'THAI', 'BAR ', 'PUB ',
                                       'SWEETGREEN', 'SHAKE SHACK', 'FIVE GUYS', 'DOMINO', 'SUBWAY')),
    ('Family and Lifestyle > Subscriptions', ('NETFLIX', 'SPOTIFY', 'HULU', 'DISNEY PLUS', 'DISNEYPLUS', 'HBO', 'MAX COM',
                                              'APPLE COM BILL', 'ITUNES', 'YOUTUBE PREMIUM', 'AMAZON PRIME', 'PRIME VIDEO',
                                              'AUDIBLE', 'PEACOCK', 'PARAMOUNT', 'NYTIMES', 'WSJ', 'PATREON', 'DROPBOX',
                                              'ICLOUD', 'GOOGLE STORAGE', 'MICROSOFT 365', 'ADOBE', 'CHATGPT', 'CLAUDE AI',
                                              'ANTHROPIC', 'OPENAI', 'SUBSCRIPTION', 'MEMBERSHIP', 'PELOTON', 'GYM',
                                              'PLANET FITNESS', 'EQUINOX', 'LA FITNESS', 'SIRIUSXM', 'DUOLINGO')),
    ('Family and Lifestyle > Travel and vacations', ('AIRLINE', 'AIRLINES', 'DELTA AIR', 'UNITED AIR', 'AMERICAN AIR',
                                                     'SOUTHWEST', 'JETBLUE', 'ALASKA AIR', 'MARRIOTT', 'HILTON', 'HYATT',
                                                     'AIRBNB', 'VRBO', 'EXPEDIA', 'BOOKING COM', 'HOTEL', 'RESORT',
                                                     'HERTZ', 'AVIS', 'ENTERPRISE RENT', 'TRAVEL', 'CRUISE')),
    ('Family and Lifestyle > Entertainment', ('AMC ', 'CINEMA', 'THEATER', 'THEATRE', 'TICKETMASTER', 'STUBHUB',
                                              'STEAM', 'PLAYSTATION', 'XBOX', 'NINTENDO', 'CONCERT', 'MUSEUM', 'BOWLING',
                                              'GOLF', 'REGAL', 'EVENTBRITE')),
    ('Family and Lifestyle > Education and tuition', ('TUITION', 'UNIVERSITY', 'COLLEGE', 'SCHOOL', 'COURSERA', 'UDEMY',
                                                      'TUTOR', 'DAYCARE', 'CHILD CARE', 'KINDERCARE', 'BRIGHT HORIZONS')),
    ('Family and Lifestyle > Clothing', ('NORDSTROM', 'GAP ', 'OLD NAVY', 'H M', 'ZARA', 'UNIQLO', 'NIKE', 'ADIDAS',
                                         'LULULEMON', 'MACY', 'J CREW', 'BANANA REPUBLIC', 'TJ MAXX', 'MARSHALLS',
                                         'ROSS STORES', 'FOOT LOCKER')),
    ('Family and Lifestyle > Personal care', ('SALON', 'BARBER', 'SPA ', 'ULTA', 'SEPHORA', 'NAIL', 'MASSAGE',
                                              'GREAT CLIPS', 'SUPERCUTS')),
    ('Healthcare > Prescriptions', ('CVS PHARMACY', 'WALGREENS', 'RITE AID', 'PHARMACY', 'RX ')),
    ('Healthcare > Dental and vision', ('DENTAL', 'DENTIST', 'ORTHODONT', 'VISION', 'OPTOMETR', 'EYE CARE', 'WARBY')),
    ('Healthcare > Insurance premiums', ('BLUE CROSS', 'BCBS', 'AETNA', 'CIGNA', 'UNITEDHEALTH', 'KAISER', 'HUMANA',
                                         'HEALTH INS')),
    ('Healthcare > Medical expenses', ('HOSPITAL', 'MEDICAL', 'CLINIC', 'URGENT CARE', 'LABCORP', 'QUEST DIAG',
                                       'PHYSICIAN', 'DR ', 'HEALTH', 'PEDIATRIC')),
    ('Financial Commitments > Insurance premiums', ('LIFE INS', 'NORTHWESTERN MUTUAL', 'METLIFE', 'PRUDENTIAL',
                                                    'NEW YORK LIFE', 'DISABILITY INS', 'UMBRELLA')),
    ('Financial Commitments > Loan payments', ('STUDENT LOAN', 'NAVIENT', 'NELNET', 'SALLIE MAE', 'GREAT LAKES',
                                               'MOHELA', 'SOFI LOAN', 'LENDING CLUB', 'PERSONAL LOAN', 'LOAN PAYMENT')),
    ('Financial Commitments > Charitable contributions', ('DONATION', 'CHARITY', 'RED CROSS', 'UNICEF', 'CHURCH',
                                                          'FOUNDATION', 'GOFUNDME', 'TITHE')),
    ('Financial Commitments > Bank fees and interest', ('OVERDRAFT', 'MONTHLY SERVICE FEE', 'SERVICE CHARGE',
                                                        'FOREIGN TRANSACTION FEE', 'LATE FEE', 'INTEREST CHARGE',
                                                        'ANNUAL FEE', 'WIRE FEE', 'ATM FEE', 'PURCHASE INTEREST')),
    ('Other > Taxes', ('IRS ', 'US TREASURY TAX', 'FRANCHISE TAX', 'DEPT OF REVENUE', 'STATE TAX')),
    ('Family and Lifestyle > Shopping', ('AMAZON', 'AMZN', 'TARGET', 'WALMART', 'BEST BUY', 'EBAY', 'ETSY', 'IKEA',
                                         'WAYFAIR', 'BED BATH', 'APPLE STORE', 'ELECTRONICS', 'APPLE COM', 'CRATE BARREL', 'POTTERY BARN',
                                         'DOLLAR TREE', 'MICHAELS', 'KOHL', 'CHEWY', 'PETCO', 'PETSMART')),
]

# Map statement-provided category labels (e.g. from bank CSV exports) to ours.
EXTERNAL_CATEGORY_MAP: dict[str, str] = {
    'GROCERIES': 'Food and Dining > Groceries', 'SUPERMARKETS': 'Food and Dining > Groceries',
    'RESTAURANTS': 'Food and Dining > Restaurants', 'FOOD DRINK': 'Food and Dining > Restaurants',
    'DINING': 'Food and Dining > Restaurants', 'GAS': 'Transportation > Fuel', 'GASOLINE': 'Transportation > Fuel',
    'GAS AUTOMOTIVE': 'Transportation > Fuel', 'TRAVEL': 'Family and Lifestyle > Travel and vacations',
    'AIRFARE': 'Family and Lifestyle > Travel and vacations', 'LODGING': 'Family and Lifestyle > Travel and vacations',
    'ENTERTAINMENT': 'Family and Lifestyle > Entertainment', 'SHOPPING': 'Family and Lifestyle > Shopping',
    'MERCHANDISE': 'Family and Lifestyle > Shopping', 'HEALTH WELLNESS': 'Healthcare > Medical expenses',
    'BILLS UTILITIES': 'Housing > Utilities', 'UTILITIES': 'Housing > Utilities',
    'PERSONAL': 'Family and Lifestyle > Personal care', 'EDUCATION': 'Family and Lifestyle > Education and tuition',
    'HOME': 'Housing > Maintenance and repairs', 'AUTOMOTIVE': 'Transportation > Maintenance',
    'FEES ADJUSTMENTS': 'Financial Commitments > Bank fees and interest', 'GIFTS DONATIONS': 'Financial Commitments > Charitable contributions',
    'PROFESSIONAL SERVICES': 'Other > Miscellaneous',
}
