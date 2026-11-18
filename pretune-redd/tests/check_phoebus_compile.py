"""Run with Jython and the Phoebus jars on the Java classpath.

Phoebus compiles display scripts through a Java Reader. Unlike execfile,
that route rejects Python encoding declarations in an already decoded source.
Imported Python modules still need their encoding declarations.
"""
import os
import xml.etree.ElementTree as ET


def main():
    from java.io import FileInputStream, InputStreamReader
    from org.python.util import PythonInterpreter

    base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    display = ET.parse(os.path.join(base, 'pretune.bob'))
    scripts = sorted(set(s.get('file') for s in display.iter('script') if s.get('file')))
    interpreter = PythonInterpreter()
    try:
        for name in scripts:
            reader = InputStreamReader(FileInputStream(os.path.join(base, name)))
            try:
                interpreter.compile(reader, name)
            finally:
                reader.close()
            print('PASS: ' + name)
    finally:
        interpreter.close()


if __name__ == '__main__':
    main()
