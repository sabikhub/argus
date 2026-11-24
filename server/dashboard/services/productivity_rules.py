"""Productivity rules editor.

ProductivityRule.save() normalises the pattern. The form normalises it first too, so the uniqueness check
and its message see the value that will be stored.
"""
from django import forms
from django.utils.translation import gettext_lazy as _

from analytics.models import ProductivityRule, normalize_pattern
from companies.models import Department

DUPLICATE = _("There is already a rule for this pattern here.")


class ProductivityRuleForm(forms.ModelForm):
    class Meta:
        model = ProductivityRule
        fields = ["match_type", "pattern", "category", "department"]
        labels = {
            "match_type": _("Match"),
            "pattern": _("App or website"),
            "category": _("Counts as"),
            "department": _("Applies to"),
        }
        help_texts = {
            "pattern": _(
                "An app's file name (excel.exe) or a website (facebook.com also covers m.facebook.com). "
                "A pasted link is trimmed to its site."
            ),
        }

    def __init__(self, company, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.company = company
        department = self.fields["department"]
        department.queryset = Department.objects.filter(company=company).order_by("name")
        department.empty_label = _("Whole company")
        department.required = False

    def clean(self):
        cleaned = super().clean()
        match_type, pattern = cleaned.get("match_type"), cleaned.get("pattern")
        if not match_type or pattern is None:
            return cleaned
        normalized = normalize_pattern(match_type, pattern)
        if not normalized:
            self.add_error("pattern", _("Enter an app name or a website."))
            return cleaned
        cleaned["pattern"] = normalized
        clash = ProductivityRule.objects.filter(
            company=self.company, department=cleaned.get("department"), match_type=match_type, pattern=normalized
        )
        if self.instance.pk:
            clash = clash.exclude(pk=self.instance.pk)
        if clash.exists():
            self.add_error("pattern", DUPLICATE)
        return cleaned


def rule_fields(rule):
    """The rule as audit `extra`."""
    return {
        "match_type": rule.match_type,
        "pattern": rule.pattern,
        "category": rule.category,
        "department": rule.department_id,
    }
