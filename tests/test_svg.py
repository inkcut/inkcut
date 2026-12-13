"""
Copyright (c) 2018, Jairus Martin.

Distributed under the terms of the GPL v3 License.

The full license is in the file LICENSE, distributed with this software.

Created on Mar 14, 2018

@author: jrm
"""
import os
import pytest
from glob import glob

from inkcut.core.svg import QtSvgDoc


@pytest.mark.parametrize('path', glob('tests/data/*.svg'))
def test_svg(path):
    """ Make sure the document can be parsed """
    try:
        doc = QtSvgDoc(path)
    except NotImplementedError as e:
         pytest.skip(str(e))


@pytest.mark.parametrize('ids, paths', [
    (['g860'], ['path979']),
    (['g865'], ['path979', 'path981']),
])
def test_svg_select_group(ids, paths):
    """ Selecting a group by id must keep the paths inside it and nothing
    else (eg 'Cut selection' from Inkscape on text converted to paths)
    """
    path = 'tests/data/groups.svg'
    selected = QtSvgDoc(path, ids=ids)
    expected = QtSvgDoc(path, ids=paths)
    assert not selected.isEmpty()
    assert selected.elementCount() == expected.elementCount()
    assert selected.boundingRect() == expected.boundingRect()


def subpaths(path):
    """ The points of each subpath of a QPainterPath """
    result = []
    for i in range(path.elementCount()):
        e = path.elementAt(i)
        if e.isMoveTo():
            result.append([])
        result[-1].append((round(e.x, 6), round(e.y, 6)))
    return result


@pytest.mark.parametrize('fill, closed', [
    (None, True),  # Filled from the svg element
    ('style="fill:#000"', True),
    ('fill="none"', False),
    ('style="fill:none"', False),
    ('fill="none" style="fill:red"', True),  # Style wins
])
def test_svg_open_filled_path(tmp_path, fill, closed):
    """ A fill closes an open subpath, so its outline must be cut closed
    """
    svg = open('tests/data/open-filled-path.svg').read()
    if fill:
        svg = svg.replace('<path id="stem"', '<path id="stem" ' + fill)
    f = tmp_path / 'stem.svg'
    f.write_text(svg)
    stem = subpaths(QtSvgDoc(str(f), ids=['stem']))
    assert len(stem) == 1
    assert (stem[0][0] == stem[0][-1]) == closed
