"""Parse explicit image assignments from a slide brief."""
import re
TAG=r'(?:Figure|Fig\.?|图)\s*S?\d+[a-z]?'
def requests(task):
 targets={}
 for line in task.splitlines():
  if not line.startswith('Slide '):continue
  m=re.fullmatch(r'Slide (\d+)\s*\|\s*('+TAG+r')\s*\|\s*page (\d+)\s*\|\s*([^|]+)\|\s*([^|]+)',line)
  if not m or int(m[1]) in targets:raise ValueError('ambiguous assignment')
  targets[int(m[1])]=dict(label=m[2],page=int(m[3]),entity=m[4].strip(),state=m[5].strip())
 if not targets:raise ValueError('explicit assignments needed')
 return targets
