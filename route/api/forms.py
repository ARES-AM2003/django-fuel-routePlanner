from django import forms


class TripParams(forms.Form):
    start = forms.CharField(max_length=80)
    finish = forms.CharField(max_length=80)
    start_fuel = forms.FloatField(required=False, min_value=0, max_value=50)
    include_detour = forms.CharField(required=False)
    min_gallons = forms.FloatField(required=False, min_value=0, max_value=25)

    def clean_start_fuel(self):
        return self.cleaned_data["start_fuel"]  # None means a full tank, charged

    def clean_min_gallons(self):
        return self.cleaned_data["min_gallons"] or 0.0

    def clean_include_detour(self):
        value = self.cleaned_data["include_detour"].lower()
        if value not in ("", "true", "false"):
            raise forms.ValidationError("Use true or false.")
        return value != "false"  # the drive to each station counts unless switched off
