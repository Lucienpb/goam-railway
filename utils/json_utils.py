from utils.storage import read_document, write_document


def load_json(path):
    data, _ = read_document(path)
    return {} if data is None else data


def save_json(path, data):
    _, version = read_document(path)
    write_document(path, data, version)
