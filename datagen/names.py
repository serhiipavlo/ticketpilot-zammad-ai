"""Name/city/contact banks for synthetic customers and operators (English world)."""

FIRST_M = ["James", "Michael", "David", "John", "Robert", "Daniel", "Matthew", "Andrew",
           "Ryan", "Kevin", "Brian", "Jason", "Eric", "Mark", "Steven", "Adam",
           "Nathan", "Tyler", "Aaron", "Patrick"]
FIRST_F = ["Emily", "Sarah", "Jessica", "Ashley", "Amanda", "Rachel", "Megan", "Lauren",
           "Hannah", "Olivia", "Emma", "Grace", "Chloe", "Anna", "Laura", "Katie",
           "Julia", "Claire", "Natalie", "Sophia"]
SURNAMES = ["Smith", "Johnson", "Williams", "Brown", "Jones", "Miller", "Davis",
            "Wilson", "Anderson", "Taylor", "Thomas", "Moore", "Martin", "Lee",
            "Thompson", "White", "Harris", "Clark", "Lewis", "Walker", "Hall",
            "Young", "King", "Wright", "Scott"]

CITIES = ["Austin", "Denver", "Seattle", "Portland", "Chicago", "Boston", "Atlanta",
          "Phoenix", "San Diego", "Dallas", "Columbus", "Nashville", "Charlotte",
          "Detroit", "Baltimore", "Milwaukee", "Albuquerque", "Tucson", "Fresno", "Omaha"]

EMAIL_DOMAINS = {"gmail.com": 55, "yahoo.com": 15, "outlook.com": 12, "icloud.com": 8,
                 "hotmail.com": 6, "proton.me": 4}


def make_person(rng):
    """Returns dict(first, last, gender, full)."""
    gender = "f" if rng.random() < 0.52 else "m"
    first = rng.choice(FIRST_F if gender == "f" else FIRST_M)
    last = rng.choice(SURNAMES)
    return {"first": first, "last": last, "gender": gender, "full": f"{first} {last}"}


def make_email(rng, person):
    from .rng import wpick
    base = f"{person['first'][0].lower()}.{person['last'].lower()}"
    if rng.random() < 0.5:
        base += str(rng.randrange(70, 99))
    return f"{base}@{wpick(rng, EMAIL_DOMAINS)}"


def make_phone(rng):
    # 555 prefix is reserved for fiction
    return f"+1-555-{rng.randrange(100, 1000):03d}-{rng.randrange(0, 10000):04d}"
