# -*- coding: utf-8 -*-
"""
Copyright (c) 2017-2020, The Inkcut Team.

Distributed under the terms of the GPL v3 License.

The full license is in the file LICENSE, distributed with this software.

Parses an SVG document into a QPainterPath. Adapted from inkscape's path
parsers written by Aaron Spike.

Created on Jan 5, 2015

@author: Jairus Martin, frmdstryr@gmail.com
@author: Aaron Spike, aaron@ekips.org
"""
import re
import math
from math import sqrt, tan, atan, atan2, cos, acos, sin, pi, radians
from lxml import etree
from copy import deepcopy
from enaml.qt.QtGui import QPainterPath, QTransform, QFont
from enaml.qt.QtCore import QPointF, QRectF

ElementType = QPainterPath.ElementType
EtreeElement = etree._Element

# Inkcut assumes 90DPI for its internal units
# It's an odd choice, but it's fine as long as it's consistent
# throughout.
INKCUT_DPI = 90.0

class QtSvgItem(QPainterPath):
    tag = None
    _nodes = None
    _uuconv = {'in': INKCUT_DPI, 'pt': 1.25, 'px': 1, 'mm': 3.5433070866,
               'cm': 35.433070866, 'm': 3543.3070866,
               'km': 3543307.0866, 'pc': 15.0, 'yd': 3240, 'ft': 1080}

    def __init__(self, e, nodes=None, **kwargs):
        if not isinstance(e, EtreeElement):
            raise TypeError("%s only works with etree Elements, "
                            "given %s" % (self, type(e)))
        elif e.tag != self.tag:
            raise ValueError("%s only works with %s elements, "
                             "given %s" % (self, self.tag, e.tag))
        super(QtSvgItem, self).__init__(**kwargs)

        self._nodes = nodes
        self._e = e

        # Parse from node
        self.parse(e)

        # Parse transform
        self *= self.parseTransform(e)

    def __imul__(self, m):
        """ Do in place multiplication by subtracting everything from itself
        then adding the multiplied values back.
        """
        tmp = m.map(self)
        self -= self
        self += tmp
        return self

    @staticmethod
    def toSubpathList(self):
        paths = []
        path = QPainterPath()
        i = 0
        while i < self.elementCount():
            e = self.elementAt(i)
            if e.type == ElementType.MoveToElement:
                if not path.isEmpty():
                    paths.append(path)
                path = QPainterPath(QPointF(e.x, e.y))
            elif e.type == ElementType.LineToElement:
                path.lineTo(QPointF(e.x, e.y))
            elif e.type == ElementType.CurveToElement:
                e1, e2 = self.elementAt(i+1), self.elementAt(i+2)
                path.cubicTo(QPointF(e.x, e.y),
                             QPointF(e1.x, e1.y),
                             QPointF(e2.x, e2.y))
                i += 2
            else:
                raise ValueError("Invalid element type %s" % (e.type,))
            i += 1
        if not path.isEmpty():
            paths.append(path)
        return paths

    @staticmethod
    def splitAtPercent(self, t):
        paths = []
        path = QPainterPath()
        i = 0
        while i < self.elementCount():
            e = self.elementAt(i)
            if e.type == ElementType.MoveToElement:
                if not path.isEmpty():
                    paths.append(path)
                path = QPainterPath(QPointF(e.x, e.y))
            elif e.type == ElementType.LineToElement:
                path.lineTo(QPointF(e.x, e.y))
            elif e.type == ElementType.CurveToElement:
                e1, e2 = self.elementAt(i+1), self.elementAt(i+2)
                path.cubicTo(QPointF(e.x, e.y),
                             QPointF(e1.x, e1.y),
                             QPointF(e2.x, e2.y))
                i += 2
            else:
                raise ValueError("Invalid element type %s" % (e.type,))
            i += 1
        if not path.isEmpty():
            paths.append(path)
        return paths

    @staticmethod
    def parseUnit(value):
        """ Returns userunits given a string representation of units
        in another system
        """

        if value is None:
            return None

        if isinstance(value, (int, float)):
            return value

        unit = re.compile('(%s)$' % '|'.join(QtSvgItem._uuconv.keys()))
        param = re.compile(
            r'(([-+]?[0-9]+(\.[0-9]*)?|[-+]?\.[0-9]+)([eE][-+]?[0-9]+)?)')

        p = param.match(value)
        u = unit.search(value)
        if p:
            retval = float(p.string[p.start():p.end()])
        else:
            retval = 0.0
        if u:
            try:
                return retval * QtSvgItem._uuconv[u.string[u.start():u.end()]]
            except KeyError:
                pass
        return retval

    @staticmethod
    def getUnit(value):
        if not value:
            return None
        unit = re.compile('(%s)$' % '|'.join(QtSvgItem._uuconv.keys()))
        u = unit.search(value)
        if u:
            return u.string[u.start():u.end()]
        else:
            return None

    @staticmethod
    def convertToUnit(val, unit='px'):
        """ Convert from px to given unit """
        return val/QtSvgItem._uuconv[unit]

    @staticmethod
    def convertFromUnit(val, unit='px'):
        """ Convert from given unit to px """
        return QtSvgItem._uuconv[unit]*val

    def parse(self, e):
        raise NotImplementedError("Parse must be implemented in sublcasses!")

    def parseTransform(self, e):
        """ Based on simpletrasnform.py by from
        Jean-Francois Barraud, barraud@math.univ-lille1.fr

        """
        t = QTransform()

        if isinstance(e, EtreeElement):
            trans = e.attrib.get('transform', '').strip()
        else:
            trans = e # e is a string of the previous transform

        if not trans:
            return t

        m = re.match(
            r"(translate|scale|rotate|skewX|skewY|matrix)\s*\(([^)]*)\)\s*,?",
            trans)
        if m is None:
            return t

        name, args = m.group(1), m.group(2).replace(',', ' ').split()

        if name == "translate":
            # The translate(<x> [<y>]) transform function moves the object
            # by x and y. If y is not provided, it is assumed to be 0.
            dx = float(args[0])
            dy = float(args[1]) if len(args) == 2 else 0
            t.translate(dx, dy)

        elif name == "scale":
            # The scale(<x> [<y>]) transform function specifies a scale
            # operation by x and y. If y is not provided, it is assumed to
            # be equal to x.
            sx = float(args[0])
            sy = float(args[1]) if len(args) == 2 else sx
            t.scale(sx, sy)

        elif name == "rotate":
            # The rotate(<a> [<x> <y>]) transform function specifies a
            # rotation by a degrees about a given point. If optional
            # parameters x and y are not supplied, the rotation is about the
            # origin of the current user coordinate system. If optional
            # parameters x and y are supplied, the rotation is about the
            # point (x, y).
            if len(args) == 1:
                cx, cy = (0, 0)
            else:
                cx, cy = map(float, args[1:])

            t.translate(cx, cy)
            t.rotate(float(args[0]))
            t.translate(-cx, -cy)

        elif name == "skewX":
            # The skewX(<a>) transform function specifies a skew transformation
            # along the x axis by a degrees.
            t.shear(math.tan(float(args[0])*math.pi/180.0), 0)

        elif name == "skewY":
            # The skewY(<a>) transform function specifies a skew transformation
            # along the y axis by a degrees.
            t.shear(0, math.tan(float(args[0])*math.pi/180.0))

        elif name == "matrix":
            t = t*QTransform(*map(float, args))

        if m.end() < len(trans):
            t = self.parseTransform(trans[m.end():])*t

        return t

    def __str__(self):
        return self.tag


class QtSvgEllipse(QtSvgItem):
    tag = "{http://www.w3.org/2000/svg}ellipse"

    def parse(self, e):
        c = QPointF(*map(self.parseUnit, (e.attrib.get('cx', 0),
                                          e.attrib.get('cy', 0))))
        rx, ry = map(self.parseUnit, (e.attrib.get('rx', 0),
                                      e.attrib.get('ry', 0)))
        self.addEllipse(c, rx, ry)


class QtSvgCircle(QtSvgItem):
    tag = "{http://www.w3.org/2000/svg}circle"

    def parse(self, e):
        c = QPointF(*map(self.parseUnit, (e.attrib.get('cx', 0),
                                          e.attrib.get('cy', 0))))
        r = self.parseUnit(e.attrib.get('r', 0))
        self.addEllipse(c, r, r)


class QtSvgLine(QtSvgItem):
    tag = "{http://www.w3.org/2000/svg}line"

    def parse(self, e):
        x1, y1, x2, y2 = map(self.parseUnit, (
                e.attrib.get('x1', 0), e.attrib.get('y1', 0),
                e.attrib.get('x2', 0), e.attrib.get('y2', 0),
        ))
        self.moveTo(x1, y1)
        self.lineTo(x2, y2)


class QtSvgRect(QtSvgItem):
    tag = "{http://www.w3.org/2000/svg}rect"

    def parse(self, e):
        x, y, w, h, rx, ry = map(self.parseUnit, (
                    e.attrib.get('x', 0), e.attrib.get('y', 0),
                    e.attrib.get('width', 0), e.attrib.get('height', 0),
                    e.attrib.get('rx', 0), e.attrib.get('ry', 0),
                )
        )

        if rx == 0 and ry == 0:
            self.addRect(x, y, w, h)
        else:
            if rx == 0:
                rx = ry
            elif ry == 0:
                ry = rx
            self.addRoundedRect(x, y, w, h, rx, ry)


class QtSvgPath(QtSvgItem):
    tag = "{http://www.w3.org/2000/svg}path"

    # From  simplepath.py's parsePath by Aaron Spike, aaron@ekips.org
    pathdefs = {
        'M': ['L', 2, [float, float], ['x', 'y']],
        'L': ['L', 2, [float, float], ['x', 'y']],
        'H': ['H', 1, [float], ['x']],
        'V': ['V', 1, [float], ['y']],
        'C': ['C', 6, [float, float, float, float, float, float],
                        ['x', 'y', 'x', 'y', 'x', 'y']],
        'S': ['S', 4, [float, float, float, float], ['x', 'y', 'x', 'y']],
        'Q': ['Q', 4, [float, float, float, float], ['x', 'y', 'x', 'y']],
        'T': ['T', 2, [float, float], ['x', 'y']],
        'A': ['A', 7, [float, float, float, int, int, float, float],
                        ['r', 'r', 'a', 'a', 's', 'x', 'y']],
        'Z': ['L', 0, [], []]
    }

    def parsePathData(self, e):
        return e.attrib.get('d', '')

    def arc(self, x1, y1, rx, ry, phi, large_arc_flag, sweep_flag, x2o, y2o):

        # handle rotated arcs as normal arcs that are transformed as a rotation
        if phi != 0:
            x2 = x1 + (x2o - x1)*cos(radians(phi)) + (y2o - y1)*sin(radians(phi))
            y2 = y1 - (x2o - x1)*sin(radians(phi)) + (y2o - y1)*cos(radians(phi))
        else:
            x2, y2 = x2o, y2o

        # https://www.w3.org/TR/SVG/implnote.html F.6.6
        rx = abs(rx)
        ry = abs(ry)

        # https://www.w3.org/TR/SVG/implnote.html F.6.5
        x1prime = (x1 - x2)/2
        y1prime = (y1 - y2)/2

        # https://www.w3.org/TR/SVG/implnote.html F.6.6
        lamb = (x1prime*x1prime)/(rx*rx) + (y1prime*y1prime)/(ry*ry)
        if lamb >= 1:
            ry = sqrt(lamb)*ry
            rx = sqrt(lamb)*rx

        # Back to https://www.w3.org/TR/SVG/implnote.html F.6.5
        radicand = (rx*rx*ry*ry - rx*rx*y1prime*y1prime - ry*ry*x1prime*x1prime)
        radicand /= (rx*rx*y1prime*y1prime + ry*ry*x1prime*x1prime)

        if radicand < 0:
            radicand = 0

        factor = (-1 if large_arc_flag == sweep_flag else 1)*sqrt(radicand)

        cxprime = factor*rx*y1prime/ry
        cyprime = -factor*ry*x1prime/rx

        cx = cxprime + (x1 + x2)/2
        cy = cyprime + (y1 + y2)/2

        start_theta = -atan2((y1 - cy) * rx, (x1 - cx) * ry)

        start_phi = -atan2((y1 - cy) / ry, (x1 - cx) / rx)
        end_phi = -atan2((y2 - cy) / ry, (x2 - cx) / rx)

        sweep_length = end_phi - start_phi

        if sweep_length < 0 and not sweep_flag:
            sweep_length += 2 * pi
        elif sweep_length > 0 and sweep_flag:
            sweep_length -= 2 * pi

        if phi != 0:
            rotarc = QPainterPath()
            rotarc.moveTo(x1, y1)
            rotarc.arcTo(cx - rx, cy - ry, rx * 2, ry * 2,
                start_theta * 360 / 2 / pi, sweep_length * 360 / 2 / pi)

            t = QTransform()
            t.translate(x1, y1)
            t.rotate(phi)
            t.translate(-x1, -y1)
            tmp = t.map(rotarc)
            rotarc -= rotarc
            rotarc += tmp
            self.addPath(rotarc)

        else:
            self.arcTo(cx - rx, cy - ry, rx * 2, ry * 2,
                       start_theta * 360 / 2 / pi, sweep_length * 360 / 2 / pi)


    def parse(self, e):
        d = self.parsePathData(e)
        if not d:
            return

        #: A fill paints an open subpath as if it were closed, so the
        #: outline of a filled shape includes the closing edge
        filled = self.isFilled(e)
        mx = my = None
        for cmd, params in self.parsePath(d):
            if cmd == 'M':
                if filled:
                    self.closeOpenSubpath(mx, my)
                self.moveTo(*params)
                mx, my = params[0], params[1]
            elif cmd == 'C':
                self.cubicTo(*params)
            elif cmd in ['L', 'H', 'V']:
                self.lineTo(*params)
            elif cmd == 'Q':
                self.quadTo(*params)
            elif cmd == 'A':
                x1 = self.currentPosition().x()
                y1 = self.currentPosition().y()
                (rx, ry, x_axis_rotation, large_arc_flag, sweep_flag, x2, y2) = params
                self.arc(x1, y1, rx, ry, x_axis_rotation, large_arc_flag, sweep_flag, x2, y2)

            elif cmd == 'Z':
                self.lineTo(mx, my)  # not self.closeSubpath() as arc() may have internal moveTo calls
        if filled:
            self.closeOpenSubpath(mx, my)

    def closeOpenSubpath(self, mx, my):
        """ Close the subpath started at mx, my, unless it already ends
        there. Done with a line rather than closeSubpath() as arc() may
        have internal moveTo calls.

        """
        if mx is None:
            return
        p = self.currentPosition()
        if (p.x(), p.y()) != (mx, my):
            self.lineTo(mx, my)

    @staticmethod
    def isFilled(e):
        """ Whether the element is filled. Its fill is inherited from its
        ancestors if not set, and is black if set nowhere (per the SVG
        spec), so only fill none leaves it unfilled.

        """
        while e is not None:
            fill = None
            for item in e.attrib.get('style', '').split(';'):
                k, _, v = item.partition(':')
                if k.strip().lower() == 'fill':
                    fill = v
            if fill is None:
                fill = e.attrib.get('fill')
            if fill is not None and fill.strip().lower() != 'inherit':
                return fill.strip().lower() != 'none'
            e = e.getparent()
        return True

    def pathLexer(self, d):
        """
        From  simplepath.py's parsePath by Aaron Spike, aaron@ekips.org

        returns and iterator that breaks path data
        identifies command and parameter tokens
        """
        offset = 0
        length = len(d)
        delim = re.compile(r'[ \t\r\n,]+')
        command = re.compile(r'[MLHVCSQTAZmlhvcsqtaz]')
        parameter = re.compile(
            r'(([-+]?[0-9]+(\.[0-9]*)?|[-+]?\.[0-9]+)([eE][-+]?[0-9]+)?)')
        while True:
            m = delim.match(d, offset)
            if m:
                offset = m.end()
            if offset >= length:
                break
            m = command.match(d, offset)
            if m:
                yield [d[offset:m.end()], True]
                offset = m.end()
                continue
            m = parameter.match(d, offset)
            if m:
                yield [d[offset:m.end()], False]
                offset = m.end()
                continue
            raise ValueError('Invalid path data at %s!' % offset)

    def parsePath(self, d):
        """
        From  simplepath.py's parsePath by Aaron Spike, aaron@ekips.org

        Parse SVG path and return an array of segments.
        Removes all shorthand notation.
        Converts coordinates to absolute.
        """
        lexer = self.pathLexer(d)

        pen = (0.0, 0.0)
        subPathStart = pen
        lastControl = pen
        lastCommand = ''

        while True:
            try:
                token, isCommand = next(lexer)
            except StopIteration:
                break
            params = []
            needParam = True
            if isCommand:
                if not lastCommand and token.upper() != 'M':
                    raise ValueError('Invalid path, must begin with moveto ('
                                     'M or m), given %s.' % lastCommand)
                else:
                    command = token
            else:
                # command was omited
                # use last command's implicit next command
                needParam = False
                if lastCommand:
                    if lastCommand.isupper():
                        command = self.pathdefs[lastCommand][0]
                    else:
                        command = self.pathdefs[lastCommand.upper()][0].lower()
                else:
                    raise ValueError('Invalid path, no initial command.')
            numParams = self.pathdefs[command.upper()][1]
            while numParams > 0:
                if needParam:
                    try:
                        token, isCommand = next(lexer)
                        if isCommand:
                            raise ValueError('Invalid number of parameters '
                                             'for %s' % (command, ))
                    except StopIteration:
                        raise Exception('Unexpected end of path')
                cast = self.pathdefs[command.upper()][2][-numParams]
                param = cast(token)
                if command.islower():
                    if self.pathdefs[command.upper()][3][-numParams] == 'x':
                        param += pen[0]
                    elif self.pathdefs[command.upper()][3][-numParams] == 'y':
                        param += pen[1]
                params.append(param)
                needParam = True
                numParams -= 1
            # segment is now absolute so
            outputCommand = command.upper()

            # Flesh out shortcut notation
            if outputCommand in ('H', 'V'):
                if outputCommand == 'H':
                    params.append(pen[1])
                if outputCommand == 'V':
                    params.insert(0, pen[0])
                outputCommand = 'L'
            if outputCommand in ('S', 'T'):
                params.insert(0,pen[1]+(pen[1]-lastControl[1]))
                params.insert(0,pen[0]+(pen[0]-lastControl[0]))
                if outputCommand == 'S':
                    outputCommand = 'C'
                if outputCommand == 'T':
                    outputCommand = 'Q'

            # current values become "last" values
            if outputCommand == 'M':
                subPathStart = tuple(params[0:2])
                pen = subPathStart
            if outputCommand == 'Z':
                pen = subPathStart
            else:
                pen = tuple(params[-2:])

            if outputCommand in ('Q', 'C'):
                lastControl = tuple(params[-4:-2])
            else:
                lastControl = pen

            lastCommand = command

            yield [outputCommand, params]


class QtSvgPolyline(QtSvgPath):
    tag = "{http://www.w3.org/2000/svg}polyline"

    def parsePathData(self, e):
        d = e.attrib.get('points', '')
        if not d:
            return

        return 'M '+d


class QtSvgPolygon(QtSvgPolyline):
    tag = "{http://www.w3.org/2000/svg}polygon"

    def parsePathData(self, e):
        d = super(QtSvgPolygon, self).parsePathData(e)
        if not d:
            return
        return d+' Z'


class QtSvgUse(QtSvgItem):
    tag = "{http://www.w3.org/2000/svg}use"
    xlink = "{http://www.w3.org/1999/xlink}href"

    def parseLink(self, e):
        link = e.attrib.get(self.xlink, '').split("#")
        if len(link) != 2:
            raise NotImplementedError(
                    "Cannot link to documents outside this "
                    "document, given %s!" % ("#".join(link),))
        link, id = link

        svg = e.getroottree().getroot()
        ref = svg.xpath('//*[@id="%s"]' % id)
        if len(ref) > 0:
            return ref[0]

    def parse(self, e):
        ref = self.parseLink(e)
        if ref is None:
            return
        elif ref.tag == QtSvgSymbol.tag:
            self.addPath(QtSvgSymbol(ref, self._nodes))
        else:
            g = etree.Element(QtSvgG.tag)
            g.append(deepcopy(ref))
            self.addPath(QtSvgG(g, self._nodes))

    def parseTransform(self, e):
        t = super(QtSvgUse, self).parseTransform(e)
        if isinstance(e, EtreeElement):
            x, y = map(self.parseUnit, (e.attrib.get('x', 0),
                                        e.attrib.get('y', 0)))
            t.translate(x, y)
        return t


class QtSvgText(QtSvgItem):
    tag = "{http://www.w3.org/2000/svg}text"

    stylemap = {
        'normal': QFont.StyleNormal,
        'italic': QFont.StyleItalic,
        'oblique': QFont.StyleOblique
    }

    def parse(self, e):
        x, y = map(self.parseUnit, (e.attrib.get('x', 0),
                                    e.attrib.get('y', 0)))
        font = self.parseFont(e)
        self.addText(x, y, font, e.text)

    def parseFont(self, e):
        """
        font-style:italic;
        font-variant:normal;
        font-weight:500;
        font-stretch:normal;
        font-size:40px;
        line-height:125%;
        font-family:Ubuntu;
        -inkscape-font-specification:'Ubuntu, Medium Italic';
        text-align:start;
        letter-spacing:0px;
        word-spacing:0px;
        writing-mode:lr-tb;
        text-anchor:start;
        fill:#000000;
        fill-opacity:1;
        stroke:none;
        stroke-width:1px;
        stroke-linecap:butt;
        stroke-linejoin:miter;
        stroke-opacity:1

        """
        font = QFont()
        styles = {}
        for item in e.attrib.get('style', '').split(";"):
            k, v = item.split(":")
            styles[k.lower()] = v.lower()

        if 'font-style' in styles:
            font.setStyle(self.stylemap.get(
                styles['font-style'].lower(), 'normal'))
        # if 'font-variant' in styles:
        if 'font-weight' in styles:
            font.setWeight(self.parseUnit(styles['font-weight']))
        if 'font-stretch' in styles:
            font.setStretch(self.parseUnit(styles['font-stretch']))
        if 'font-size' in styles:
            font.setPixelSize(self.parseUnit(styles['font-size']))
        if 'font-family' in styles:
            font.setFamily(styles['font-family'])
        # if 'line-height' in styles:
        #    font.setLineHeight(self.parseUnit(styles['font-size']))
        return font


class QtSvgG(QtSvgItem):
    tag = "{http://www.w3.org/2000/svg}g"

    def parse(self, e):
        valid_nodes = self._nodes
        for node in e:
            if node.tag == QtSvgText.tag:
                raise ValueError("Text nodes are not supported. "
                                 "Please convert all text to paths and "
                                 "re-open the document.")
            if valid_nodes and node not in valid_nodes:
                continue

            for cls in [
                        QtSvgG,
                        QtSvgDoc,
                        QtSvgPath,
                        QtSvgRect,
                        QtSvgCircle,
                        QtSvgEllipse,
                        QtSvgPolygon,
                        QtSvgPolyline,
                        QtSvgLine,
                        QtSvgUse,
                        #QtSvgText
                    ]:
                if node.tag == cls.tag:
                    self.addPath(cls(node, valid_nodes))
                    break


class QtSvgSymbol(QtSvgG):
    tag = "{http://www.w3.org/2000/svg}symbol"


class QtSvgDoc(QtSvgG):
    tag = "{http://www.w3.org/2000/svg}svg"

    def __init__(self, e, ids=None, parent=False, dpi_default=96.0, dpi_auto_detect_inkscape=True):
        """
        Creates a QtPainterPath from an SVG document applying all transforms.

        Does NOT include any styling.

        Parameters
        ----------
            e: Element or string
                An lxml etree.Element or an argument to pass to etree.parse()
            ids: List
                List of node ids to include. If not given all will be used.
        """
        self.dpi_default = dpi_default
        self.dpi_auto_detect_inkscape = dpi_auto_detect_inkscape

        is_etree = isinstance(e, EtreeElement)
        self.isParentSvg = parent or not is_etree
        if self.isParentSvg:
            if not is_etree:
                if isinstance(e, str) and e.startswith("<?xml"):
                    e = self._svg = etree.fromstring(e.encode())
                else:
                    self._doc = etree.parse(e)
                    e = self._svg = self._doc.getroot()
            if ids:
                nodes = set()
                xpath = self._svg.xpath
                for node_id in ids:
                    nodes.update(set(xpath('//*[@id="%s"]' % node_id)))

                # Find all nodes and their parents
                valid_nodes = set()
                for node in nodes:
                    valid_nodes.update(node.iter())
                    parent = node.getparent()
                    while parent is not None:
                        valid_nodes.add(parent)
                        parent = parent.getparent()
                self._nodes = valid_nodes

            self.viewBox = QRectF(0, 0, -1, -1)
        super(QtSvgDoc, self).__init__(e, self._nodes)

    # Return the DPI of the inkscape document detected
    # based on the version information in the SVG
    # or None if we could not definitely identify it
    # as an Inkscape document.
    @staticmethod
    def dpiDetectFromInkscapeVersionAttribute(e):
        inkscapeVersionAttribute = e.attrib.get("{http://www.inkscape.org/namespaces/inkscape}version", None)
        if not inkscapeVersionAttribute:
            return None
        inkscapeVersionAttributeSplit = inkscapeVersionAttribute.split(" ")
        if len(inkscapeVersionAttributeSplit) <= 0:
            return None
        inkscapeVersion = inkscapeVersionAttributeSplit[0]
        inkscapeVersionSplit = inkscapeVersion.split(".")
        # This try block is just in case we encounter a non-integer
        # in one of the major or minor versions.  In this case,
        # we can't reliably detect the DPI based on unit, so we need to
        # return None.
        try:
            # It's at least 2 digits, so pick out the major and minor versions.
            if (len(inkscapeVersionSplit) >= 2):
                inkscapeMajorVersion = int(inkscapeVersionSplit[0])
                inkscapeMinorVersion = int(inkscapeVersionSplit[1])
                if (inkscapeMajorVersion == 0 and inkscapeMinorVersion < 92):
                    # Inkscape units are assumed to be 90dpi by older versions of Inkscape
                    # if they are not explicitly specified, so we scale appropriately
                    # for older documents.
                    return 90.0
                else:
                    return 96.0
            elif (len(inkscapeVersionSplit) >= 1):
                inkscapeMajorVersion = int(inkscapeVersionSplit[0])
                if (inkscapeMajorVersion >= 1):
                    return 96.0
            else:
                # Not enough version information to make a correct decision,
                # so we must return None.
                return None
        except ValueError:
            # Version could not be parsed, assume it's a really old one
            # at 90dpi.
            return None
        return None

    def parseTransform(self, e):
        t = QTransform()
        # transforms don't apply to the root svg element, but we do need to
        # take into account the viewBox there
        if self.isParentSvg:
            # Establish the default units.
            # Inkscape assumes 96dpi if units are not explicitly given
            # because this is specified in the CSS specification.

            # If we're detecting DPI based on Inkscape
            # defaults for various versions, go ahead and do that.
            # Otherwise, we'll fall back to the configuration default DPI setting.
            dpi = self.dpi_default
            if self.dpi_auto_detect_inkscape:
                dpi_detected = QtSvgDoc.dpiDetectFromInkscapeVersionAttribute(e)
                # If we detected something, use it.
                # otherwise, we just use the system default
                if dpi_detected:
                    dpi = dpi_detected

            # px is the unit used when none is given, so "512px" and "512"
            # are the same size.
            width = e.attrib.get("width", None)
            xscale = 1.0
            if QtSvgItem.getUnit(width) in (None, "px"):
                xscale = INKCUT_DPI / dpi

            height = e.attrib.get("height", None)
            yscale = 1.0
            if QtSvgItem.getUnit(height) in (None, "px"):
                yscale = INKCUT_DPI / dpi

            # I think perhaps we need to keep this one
            # because otherwise we won't correctly convert
            # the units inside the document.
            viewBox = e.attrib.get('viewBox', None)
            x = 0
            y = 0
            if viewBox is not None:
                # If there is a viewbox, we
                # need to translate the origin, scale,
                # and then translate it back in order to
                # preserve the intended structure of the given SVG
                # document.
                (x, y, innerWidth, innerHeight) = map(self.parseUnit,
                                                      re.split("[ ,]+",
                                                               viewBox))

                # A percentage is relative to the page showing the image, so
                # it is not a size (eg Affinity exports width="100%"). Use the
                # size of the viewBox, the same as when it is not given.
                if not any(v is None or v.strip().endswith("%")
                           for v in (width, height)):
                    xscale = xscale * self.parseUnit(width) / innerWidth
                    yscale = yscale * self.parseUnit(height) / innerHeight

            # First, translate the origin if the viewbox gives us one.
            t.translate(-x*xscale, -y*yscale)
            # Next, scale the drawing to the viewport and DPI because
            # the remaining elements of the drawing will be based on
            # the viewbox unit size
            t.scale(xscale, yscale)
        else:
            x, y = map(self.parseUnit, (e.attrib.get('x', 0),
                                        e.attrib.get('y', 0)))
            t.translate(x, y)

        return t
