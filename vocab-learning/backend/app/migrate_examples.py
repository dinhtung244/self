"""Add nullable example provenance to an existing database; safe to repeat."""
from .db import migrate_example_source

if __name__ == '__main__':
    migrate_example_source()
    print('Example source migration completed.')
