import re

from django import forms

from .models import ClearanceType, User

INPUT = {"class": "input"}
HOLD_CATEGORIES = [
    ("Outstanding fees", "Outstanding fees"),
    ("Unreturned item", "Unreturned item"),
    ("Damage or loss charge", "Damage or loss charge"),
    ("Missing record or result", "Missing record or result"),
    ("Pending project or requirement", "Pending project or requirement"),
    ("Other", "Other"),
]


class LoginForm(forms.Form):
    identifier = forms.CharField(
        label="Reg. No., Staff ID or university email", max_length=120,
        widget=forms.TextInput(attrs={**INPUT, "autocomplete": "username", "placeholder": "e.g. IN16/00019/23",
                                      "autocapitalize": "none"}),
    )
    password = forms.CharField(
        widget=forms.PasswordInput(attrs={**INPUT, "autocomplete": "current-password"})
    )
    remember = forms.BooleanField(label="Keep me signed in on this device", required=False)


class ApplicationForm(forms.Form):
    clearance_type = forms.ChoiceField(label="Clearance purpose", choices=ClearanceType.choices,
                                       widget=forms.Select(attrs=INPUT))
    confirm = forms.BooleanField(
        label="I confirm that my details are correct and understand how my records will be used for clearance."
    )


class PaymentReferenceForm(forms.Form):
    reference = forms.CharField(
        label="Payment or evidence reference", max_length=40, min_length=5,
        widget=forms.TextInput(attrs={**INPUT, "placeholder": "e.g. M-Pesa code or bank slip number"}),
    )
    note = forms.CharField(label="Note (optional)", max_length=300, required=False,
                           widget=forms.Textarea(attrs={**INPUT, "rows": 2}))

    def clean_reference(self):
        value = self.cleaned_data["reference"].strip().upper()
        if not re.fullmatch(r"[A-Z0-9/\-]{5,40}", value):
            raise forms.ValidationError("Use letters, numbers, hyphens or slashes only.")
        return value


class TOTPField(forms.CharField):
    def __init__(self, **kwargs):
        kwargs.setdefault("label", "6-digit authenticator code")
        kwargs.setdefault("max_length", 6)
        kwargs.setdefault("min_length", 6)
        kwargs.setdefault("widget", forms.TextInput(attrs={
            "class": "input text-center text-2xl tracking-[0.5em]", "inputmode": "numeric",
            "autocomplete": "one-time-code", "pattern": "[0-9]{6}",
        }))
        super().__init__(**kwargs)

    def clean(self, value):
        value = super().clean(value)
        if value and not re.fullmatch(r"[0-9]{6}", value):
            raise forms.ValidationError("Enter the six digits from your authenticator app.")
        return value


class TOTPForm(forms.Form):
    totp_code = TOTPField()


class DecisionForm(forms.Form):
    decision = forms.ChoiceField(choices=[("clear", "Clear student"), ("hold", "Flag a hold")],
                                 widget=forms.RadioSelect)
    version = forms.IntegerField(widget=forms.HiddenInput)
    hold_category = forms.ChoiceField(choices=HOLD_CATEGORIES, required=False,
                                      widget=forms.Select(attrs=INPUT))
    amount_due = forms.DecimalField(label="Amount owed in KES (optional)", required=False, min_value=0,
                                    max_digits=10, decimal_places=2,
                                    widget=forms.NumberInput(attrs={**INPUT, "step": "0.01"}))
    hold_reason = forms.CharField(label="Student-facing explanation", required=False, max_length=500,
                                  widget=forms.Textarea(attrs={**INPUT, "rows": 2}))
    resolution_instructions = forms.CharField(label="Resolution instructions", required=False, max_length=500,
                                              widget=forms.Textarea(attrs={**INPUT, "rows": 2}))
    internal_note = forms.CharField(label="Internal note (not shared with the student)", required=False,
                                    max_length=500, widget=forms.Textarea(attrs={**INPUT, "rows": 2}))
    send_update = forms.BooleanField(label="Send status update by SMS and email", required=False, initial=True)
    totp_code = TOTPField()

    def __init__(self, *args, row=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.row = row

    def clean(self):
        data = super().clean()
        decision = data.get("decision")
        if decision == "hold":
            for name in ("hold_category", "hold_reason", "resolution_instructions"):
                if not data.get(name):
                    self.add_error(name, "Required when flagging a hold.")
        elif decision == "clear" and self.row is not None and self.row.has_balance:
            self.add_error("decision", "This student has a verified balance and cannot be cleared yet.")
        return data


class CSVUploadForm(forms.Form):
    file = forms.FileField(label="CSV register (UTF-8, up to 2 MB)",
                           widget=forms.ClearableFileInput(attrs={"class": "input", "accept": ".csv,text/csv"}))

    def clean_file(self):
        upload = self.cleaned_data["file"]
        if not upload.name.lower().endswith(".csv"):
            raise forms.ValidationError("Choose a .csv file.")
        if upload.size > 2 * 1024 * 1024:
            raise forms.ValidationError("The file is larger than 2 MB.")
        return upload


class NotificationPreferencesForm(forms.ModelForm):
    class Meta:
        model = User
        fields = ["notify_email", "notify_sms"]
        labels = {"notify_email": "Email updates", "notify_sms": "SMS updates"}
