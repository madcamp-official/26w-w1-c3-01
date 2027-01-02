from django.db import models


class Club(models.Model):
    name = models.CharField(max_length=50)
    description = models.TextField(blank=True)


class Membership(models.Model):
    club = models.ForeignKey(Club, on_delete=models.CASCADE)
    student_name = models.CharField(max_length=30)
    joined_at = models.DateTimeField(auto_now_add=True)
