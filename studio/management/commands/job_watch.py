"""지원처의 채용 공고를 지금 확인: python manage.py job_watch  (run_scheduled 가 하루 두 번쯤 자동으로 띄움)"""

from django.core.management.base import BaseCommand

from studio import jobwatch


class Command(BaseCommand):
    help = "지원처 채용 공고 확인 (잡알리오, 키가 있으면 사람인) + 예상 일정 알림"

    def handle(self, *args, **options):
        result = jobwatch.run()
        for row in result["runs"]:
            self.stdout.write(f"{row.source}: {'확인 ' + str(row.found) + '건, 새 공고 ' + str(row.new) + '건' if row.ok else '실패 — ' + row.message}")
        self.stdout.write(f"예상 일정 알림 {result['alerts']}건")
