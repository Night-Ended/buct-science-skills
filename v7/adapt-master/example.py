"""Create disposable example inputs only. Never invoked by the production entry."""
import json,sys
from pathlib import Path
from pptx import Presentation
root=Path(sys.argv[1])
root.mkdir(parents=True,exist_ok=False)
(root/'artifacts').mkdir()
def save(name,obj):
    (root/name).write_text(json.dumps(obj,ensure_ascii=False,indent=2),encoding='utf-8')
deck=Presentation()
deck.save(root/'blank.pptx')
task='Use source.txt with blank.pptx. One page, 20 seconds. Select blocks 1, 2 and 3 for title, body and notes respectively. Use the Title and Content layout.'
(root/'task.md').write_text(task)
(root/'source.txt').write_text('Paired observations\nEach pair used one sensor.\nThe survey did not test causation.\n')
save('case.json',dict(case_id='local-example',output_contract=['case_id','status','editable_source','export_artifact','content_map','compliance_checks','exceptions']))
save('material.json',dict(primary='source.txt'))
save('artifacts/slide-workorder.json',dict(mode='article',template='blank.pptx',paper='source.txt',instruction=task,
     count=1,durations=[20],seconds=20,layouts=[deck.slide_layouts[1].name],sections=[dict(page=1,title=1,body=[2],notes=[3])]))
