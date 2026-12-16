from django.db import migrations

HANJA = "徐旻材"   # 천천히 서 · 하늘 민 · 재목 재


def fill(apps, schema_editor):
	"""이력서 인적 사항에 한자 이름을 넣어 둠 (이미 적어 둔 값은 건드리지 않음)."""
	ResumeProfile = apps.get_model("studio", "ResumeProfile")
	prof = ResumeProfile.objects.order_by("id").first() or ResumeProfile.objects.create()
	if not prof.hanja_name:
		prof.hanja_name = HANJA
		prof.save(update_fields=["hanja_name"])


class Migration(migrations.Migration):
	dependencies = [("studio", "0041_resumeprofile")]
	operations = [migrations.RunPython(fill, migrations.RunPython.noop)]
