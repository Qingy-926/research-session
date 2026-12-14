"""Compatibility entry for the shipped panel renderer."""

import sys

from research_session.figures.domain_render import panel_module


def main(argv=None):
    try:
        renderer = panel_module()
    except (ValueError, ImportError, OSError) as error:
        print(f'panel renderer: {error}', file=sys.stderr)
        return 2
    return renderer.main(argv)


def __getattr__(name):
    if name.startswith('__'):
        raise AttributeError(name)
    return getattr(panel_module(), name)


if __name__ == '__main__':
    raise SystemExit(main())
