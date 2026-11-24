from celery import shared_task


@shared_task(name="capture.tasks.make_video_thumb")
def make_video_thumb(segment_id):
    raise NotImplementedError("implemented in Plan 2 Task 5")
