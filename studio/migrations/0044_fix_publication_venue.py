from django.db import migrations


def fix(apps, schema_editor):
	"""게재처가 '한국통신학회 추계' 로만 적힌 논문을 다른 논문들과 같은 이름으로."""
	apps.get_model("studio", "Publication").objects.filter(venue="한국통신학회 추계").update(venue="한국통신학회 추계학술발표회")


class Migration(migrations.Migration):
	dependencies = [("studio", "0043_resumedoc")]
	operations = [migrations.RunPython(fix, migrations.RunPython.noop)]
