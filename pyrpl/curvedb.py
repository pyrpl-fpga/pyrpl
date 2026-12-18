###############################################################################
#    pyrpl - DSP servo controller for quantum optics with the RedPitaya
#    Copyright (C) 2014-2016  Leonhard Neuhaus  (neuhaus@spectro.jussieu.fr)
#
#    This program is free software: you can redistribute it and/or modify
#    it under the terms of the GNU General Public License as published by
#    the Free Software Foundation, either version 3 of the License, or
#    (at your option) any later version.
#
#    This program is distributed in the hope that it will be useful,
#    but WITHOUT ANY WARRANTY; without even the implied warranty of
#    MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#    GNU General Public License for more details.
#
#    You should have received a copy of the GNU General Public License
#    along with this program.  If not, see <http://www.gnu.org/licenses/>.
###############################################################################


# Dummy version of CurveDB class
#
# The original version of this code uses a package called pyinstruments, which
# is a database for experimental measurement data.
# This class simulates the functionality of pyinstruments to guarantee
# standalone functionality of the rplockbox package.
# In case you
# For full performance, download pyinstruments to replace this class
# otherwise you can custimize here what is to be done to your data
#
import contextlib
import datetime
import json
import logging
import os
import pickle as file_backend
import weakref

import numpy as np

# import json as file_backend  # currently unable to store pandas

logger = logging.getLogger(name=__name__)


def _json_value(value):
    """value converted to a type that json can store (int, str or None)"""
    if value is None or isinstance(value, (bool, str)):
        return value
    try:
        return int(value)
    except (TypeError, ValueError):
        return str(value)


# optional override of CurveDB class with custom module, as defined in
# ./pyrpl/config/global_config.yml
try:
    from . import global_config

    CurveDB = __import__(global_config.general.curvedb).CurveDB
except (ImportError, AttributeError, KeyError, TypeError):
    from .directories import user_curve_dir

    class XYSeries:
        def __init__(self, x, y):
            self.x = np.asarray(x, dtype=float)
            self.y = np.asarray(y, dtype=float)

        @property
        def index(self):
            return self.x

        @property
        def values(self):
            return self.y

    class CurveDB:
        _dirname = user_curve_dir
        file_extension = ".dat"
        # cache of the names, dates and hierarchy of the curves (see index())
        index_filename = "index.json"
        _index_version = 1
        # functions called as listener(event, pk) when a curve is saved
        # (event "save") or deleted ("delete"), see add_listener()
        _listeners = []

        if not os.path.exists(
            _dirname
        ):  # if _dirname doesn't exist, some unexpected errors will occur.
            os.mkdir(_dirname)

        def __init__(self, name="some_curve"):
            """
            A CurveDB object has
            - name   = string to give the curve a name
            - pk     = integer to uniquely identify the curve (the database primary key)
            - data   = pandas.Series() object to hold any data
            - params = dict() with all kinds of parameters
            """
            self.logger = logging.getLogger(name=__name__)
            self.params = dict()
            x, y = np.array([], dtype=float), np.array([], dtype=float)
            self.data = (x, y)
            self.name = name

        @property
        def name(self):
            return self.params["name"]

        @name.setter
        def name(self, val):
            self.params["name"] = val
            return val

        @classmethod
        def create(cls, *args, **kwds):
            """
            Creates a new curve, first arguments should be either
            Series(y, index=x) or x, y.
            kwds will be passed to self.params
            """
            if len(args) == 0:
                ser = (np.array([], dtype=float), np.array([], dtype=float))
            if len(args) == 1:
                if isinstance(args[0], XYSeries):
                    x, y = args[0].index.values, args[0].values
                    ser = (x, y)
                elif isinstance(args[0], (np.array, list, tuple)):
                    ser = args[0]
                else:
                    raise ValueError(
                        "cannot recognize argument %s as numpy.array or pandas.Series.",
                        args[0],
                    )
            elif len(args) == 2:
                x = np.array(args[0])
                y = np.array(args[1])
                ser = (x, y)
            else:
                raise ValueError("first arguments should be either x or x, y")
            obj = cls()
            obj.data = ser
            obj.params = kwds
            if "name" not in obj.params:
                obj.params["name"] = "new_curve"
            if "childs" not in obj.params:
                obj.params["childs"] = None
            if ("autosave" not in kwds) or (kwds["autosave"]):
                obj.save()
            return obj

        # def plot(self):
        #     x, y = self.data
        #     Series(y, index=x).plot()

        # Implement the following methods if you want to save curves permanently
        @classmethod
        def get(cls, curve):
            if isinstance(curve, CurveDB):
                return curve
            elif isinstance(curve, list):
                return [CurveDB.get(c) for c in curve]
            else:
                pk, params, data = cls._load_file(curve)
                curve = CurveDB()
                curve._pk, curve.params = pk, params
                curve.data = tuple([np.asarray(a) for a in data])
                if isinstance(curve.data, XYSeries):  # for backwards compatibility
                    x, y = curve.data.index.values, curve.data.values
                    curve.data = (x, y)
                return curve

        @classmethod
        def _filename(cls, pk):
            return os.path.join(cls._dirname, str(pk) + cls.file_extension)

        @classmethod
        def _load_file(cls, pk):
            """returns the content [pk, params, data] of the file of curve pk"""
            # rb is for compatibility with python 3, see
            # http://stackoverflow.com/questions/5512811/builtins-typeerror-must-be-str-not-bytes
            mode = "rb" if file_backend.__name__ == "pickle" else "r"
            with open(cls._filename(pk), mode) as f:
                return file_backend.load(f)

        @classmethod
        def exists(cls, pk):
            """whether a curve with this pk is saved"""
            try:
                return os.path.getsize(cls._filename(int(pk))) > 0
            except (OSError, TypeError, ValueError):
                return False

        @classmethod
        def add_listener(cls, listener):
            """
            Calls listener(event, pk) each time a curve is saved (event "save")
            or deleted ("delete") in this process. Only a weak reference to the
            listener is kept: the listener of a deleted object is dropped.
            """
            if hasattr(listener, "__self__"):  # bound method
                ref = weakref.WeakMethod(listener)
            else:
                ref = weakref.ref(listener)
            cls._listeners.append(ref)

        @classmethod
        def remove_listener(cls, listener):
            cls._listeners[:] = [
                ref for ref in cls._listeners if ref() is not None and ref() != listener
            ]

        @classmethod
        def _notify(cls, event, pk):
            for ref in list(cls._listeners):
                listener = ref()
                if listener is None:
                    with contextlib.suppress(ValueError):
                        cls._listeners.remove(ref)
                    continue
                try:
                    listener(event, pk)
                except Exception:  # a listener must not prevent saving
                    logger.exception("Error in a listener of the curves.")

        @classmethod
        def _summary(cls, pk, stat):
            """name, date, module and hierarchy of curve pk for the index"""
            summary = {"mtime": stat.st_mtime_ns, "size": stat.st_size}
            try:
                _, params, _ = cls._load_file(pk)
                params = dict(params)
            except Exception:  # empty (pk reserved, not saved yet) or damaged file
                summary["error"] = True
                return summary
            date = params.get("date")
            if not date:  # curves saved before the date was recorded
                date = datetime.datetime.fromtimestamp(stat.st_mtime).isoformat(timespec="seconds")
            childs = params.get("childs") or []
            if not isinstance(childs, (list, tuple)):
                childs = [childs]
            summary.update(
                name=str(params.get("name", "")),
                date=str(date),
                module=_json_value(params.get("module")),
                parent=_json_value(params.get("parent")),
                childs=[_json_value(child) for child in childs],
            )
            return summary

        @classmethod
        def index(cls):
            """
            Returns a dict {pk: summary} of all saved curves, where summary is
            a dict with the keys name, date (ISO format), module, parent (pk
            or None) and childs (list of pks). A curve whose file cannot be
            read (e.g. its pk was reserved by another program that has not
            saved it yet) has the key error instead.

            The summaries are kept in the file index.json of the curve
            directory: only the curves saved since the last call are read.
            The index is only a cache: it is rebuilt if it is missing or
            damaged.
            """
            path = os.path.join(cls._dirname, cls.index_filename)
            try:
                with open(path) as f:
                    cache = json.load(f)
                if cache.get("version") != cls._index_version:
                    raise ValueError("other version")
                entries = dict(cache["curves"])
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                entries = {}
            curves = {}
            changed = False
            with os.scandir(cls._dirname) as directory:
                for entry in directory:
                    filename = entry.name
                    if not filename.endswith(cls.file_extension):
                        continue
                    try:
                        pk = int(filename[: -len(cls.file_extension)])
                        stat = entry.stat()
                    except (ValueError, OSError):
                        continue
                    key = str(pk)
                    summary = entries.get(key)
                    if not (
                        isinstance(summary, dict)
                        and summary.get("mtime") == stat.st_mtime_ns
                        and summary.get("size") == stat.st_size
                    ):
                        summary = cls._summary(pk, stat)
                        changed = True
                    curves[key] = summary
            if changed or len(curves) != len(entries):
                temporary = f"{path}.{os.getpid()}.tmp"
                try:
                    with open(temporary, "w") as f:
                        json.dump({"version": cls._index_version, "curves": curves}, f)
                    os.replace(temporary, path)  # other programs never read half a file
                except OSError as e:
                    logger.debug("Could not write the index of the curves: %s", e)
                    with contextlib.suppress(OSError):
                        os.remove(temporary)
            return {int(key): summary for key, summary in curves.items()}

        def save(self):
            with open(
                os.path.join(self._dirname, str(self.pk) + self.file_extension),
                "wb" if file_backend.__name__ == "pickle" else "w",
            ) as f:
                # wb is for compatibility with python 3
                # see http://stackoverflow.com/questions/5512811/builtins-typeerror-must-be-str-not-bytes
                data = [a.tolist() for a in self.data]
                file_backend.dump(
                    [self.pk, self.params, data],
                    f,
                )
            self._notify("save", self.pk)

        def delete(self):
            """
            Deletes the curve and its children, and removes it from the childs
            of its parent. A curve that was already deleted (e.g. as a child of
            a deleted curve) is skipped.
            """
            delpk = self.pk
            parent = self.parent
            childs = self.childs
            if isinstance(childs, list) and len(childs) > 0:
                self.logger.debug(f"Deleting all childs of curve {delpk:d}")
                for child in childs:
                    child.delete()
            self.logger.debug(f"Deleting curve {delpk:d}")
            filename = self._filename(delpk)
            try:
                os.remove(filename)
            except OSError:
                self.logger.debug("Could not find and remove the file %s. ", filename)
            if parent:
                # edit the pk list: loading parent.childs would read the
                # file of this curve, which was just removed
                childs = [pk for pk in (parent.params.get("childs") or []) if pk != delpk]
                parent.params["childs"] = childs or None
                parent.save()
            self._notify("delete", delpk)

        # Implement the following methods if you want to use a hierarchical
        # structure for curves
        @property
        def childs(self):
            """the child curves that still exist"""
            childs = self.params.get("childs")
            if not childs:
                return []
            if not isinstance(childs, (list, tuple)):
                childs = [childs]
            curves = []
            for pk in childs:
                try:
                    curves.append(CurveDB.get(pk))
                except (OSError, EOFError, ValueError, TypeError, KeyError):
                    self.logger.debug("Child curve %s of curve %s not found.", pk, self.pk)
            return curves

        @property
        def parent(self):
            """the parent curve, None if there is none or it was deleted"""
            parentid = self.params.get("parent")
            if parentid is None:
                return None
            try:
                return CurveDB.get(parentid)
            except (OSError, EOFError, ValueError, TypeError, KeyError):
                self.logger.debug("Parent curve %s of curve %s not found.", parentid, self.pk)
                return None

        def add_child(self, child_curve):
            child = CurveDB.get(child_curve)
            child.params["parent"] = self.pk
            child.save()
            childs = self.params.get("childs") or []
            self.params["childs"] = list(childs + [child.pk])
            self.save()

        @classmethod
        def all_pks(cls):
            """
            Returns:
                list of int: A list of the primary keys of all CurveDB objects on the computer.
            """
            pks = []
            for filename in os.listdir(cls._dirname):
                if filename.endswith(cls.file_extension):
                    with contextlib.suppress(ValueError):  # not a curve file
                        pks.append(int(filename[: -len(cls.file_extension)]))
            return sorted(pks, reverse=True)

        @classmethod
        def all(cls):
            """
            Returns:
                list of CurveDB: A list of all CurveDB objects on the computer.
            """
            return [cls.get(pk) for pk in cls.all_pks()]

        @property
        def pk(self):
            """
            (int): The primary Key of the
            """
            if hasattr(self, "_pk"):
                return self._pk
            else:
                pks = self.all_pks()
                if len(pks) == 0:
                    self._pk = 1
                else:
                    self._pk = max(pks) + 1
                # create the file to make this pk choice persistent
                with open(os.path.join(self._dirname, str(self._pk) + ".dat"), "w") as f:
                    f.close()
                return self._pk
            return -1
            # a proper implementation will assign the database primary key for pk
            # the primary key is used to load a curve from the storage into memory

        def sort(self):
            """numerically sorts the data series so that indexing can be used"""
            X, Y = self.data
            xs = np.array([x for (x, y) in sorted(zip(X, Y))], dtype=np.float64)
            ys = np.array([y for (x, y) in sorted(zip(X, Y))], dtype=np.float64)
            self.data = (xs, ys)

        def fit(self):
            """prototype for fitting a curve"""
            self.logger.warning("Not implemented")
            pass

        def get_child(self, name):
            """
            Returns the child of the curve with name 'name'

            Arguments:
                name (str): Name of the child curve to be retrieved. If
                    several childs have the same name, the first one is
                    returned.

            Returns:
                CurveDB: the child curve
            """
            for c in self.childs:
                if c.name == name:
                    return c
