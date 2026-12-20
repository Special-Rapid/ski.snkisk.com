"""Command line diagnostics for private recording tools."""
import argparse


class PrivateParser(argparse.ArgumentParser):
    """Keep unexpected arguments, including file paths, out of diagnostics."""

    def error(self, message):
        self.exit(2, "Invalid arguments. Use --help to check the command format.\n")
