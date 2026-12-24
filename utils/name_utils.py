#---------------------------------
# GOAM Name Normalization Utils 
#   - Build alias map from players.json
#   - Normalize input names to official names
#---------------------------------

from utils.player_records import name_key

def _alias_owners(players_df):
    """
    Build a dynamic alias map from players.json.
    Maps all nicknames and variations to the player's official name.
    """
    owners = {}

    for _, row in players_df.iterrows():
        official = row["name"].strip()
        aliases = [official, official.split()[-1]]
        for col in ["Nick1", "Nick2", "Nick3", "Nick4"]:
            if col in row and isinstance(row[col], str) and row[col].strip():
                aliases.append(row[col])
        previous_names = row.get("previous_names")
        if isinstance(previous_names, list):
            aliases.extend(previous_names)
        for alias in aliases:
            if isinstance(alias, str) and name_key(alias):
                owners.setdefault(name_key(alias), set()).add(official)
    return owners


def build_alias_map(players_df):
    owners = _alias_owners(players_df)
    return {alias: next(iter(names)) for alias, names in owners.items() if len(names) == 1}


def ambiguous_aliases(players_df):
    return {alias for alias, names in _alias_owners(players_df).items() if len(names) > 1}


def build_display_name_map(players_df):
    """
    Display name = Nick1 if exists, else official name.
    """
    display_map = {}

    for _, row in players_df.iterrows():
        official = row["name"].strip()
        nick1 = row.get("Nick1")

        if isinstance(nick1, str) and nick1.strip():
            display_map[official] = nick1.strip()
        else:
            display_map[official] = official

    return display_map


def normalize_name(name, alias_map):
    """
    Normalize any input name to the official name.
    """
    if not isinstance(name, str):
        return name

    cleaned = name_key(name)

    if cleaned in alias_map:
        return alias_map[cleaned]

    return name.title()
