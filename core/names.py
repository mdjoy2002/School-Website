import re


def format_person_name(value):
    if not value:
        return value
    name = re.sub(r"\s+", " ", str(value).strip())
    return name.upper()
