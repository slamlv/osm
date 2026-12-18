import datetime, re
import os.path
import threading
import time
import copy
from io import BytesIO
import uuid
import django.db.models
from urllib.parse import quote
from osm.utils import formated_float, resized_image, school_year, message, LoggedUserView, LoggedAdminView, \
    logged_user_view, logged_admin_view, resize_image, truncate_str, base_infos, base_header, pdf_response, check_notes, \
    zip_pdfs_response, filigrane, stamp_bytes, paste_stamp, add_fonts, seuils_par_pk
from django.db.models import Sum
from django.http import Http404, HttpResponse, JsonResponse, FileResponse
from django.shortcuts import render, get_object_or_404, redirect
from django.conf import settings
from django.urls import reverse
from django.views import View
from classroom.models import ClassRoom, Enseignements
from note.models import Period, Note
from staff.models import Personnel
from note.forms import MarksForm, SelectForm, PeriodForm, CheckForm, LevelMarksForms, MarksCopyForm
from django.utils import timezone
from fpdf import FPDF
from fpdf.fonts import FontFace
from fpdf.table import CellBordersLayout, Table
from fpdf.enums import TableHeadingsDisplay, VAlign
from authentification.models import User, School
from pandas import DataFrame
from openpyxl import load_workbook


class LivretBEPC(LoggedAdminView):
    template_name = "students_import.html"
    title = "Remplissage du Livret BEPC"

    SHEET_TO_LV2 = {
        "ALL": "Allemand",
        "ESP": "Espagnol",
        "CHI": "Chinois",
        "ARA": "Arabe",
    }

    # Feuilles à ne jamais traiter (première et dernière du template)
    SHEETS_IGNOREES = {"COUVERTURE", "DERNIERE_PAGE"}

    EVALS_ANNUELLES = (1, 2, 3, 4, 5, 6)

    COL_NOTES_START = 3
    COL_NOTES_END = 32
    COL_TOTAL = 33
    COL_MOY_ANN = 34
    COL_MOY_T1 = 35
    COL_MOY_T2 = 36
    COL_MOY_T3 = 37
    MAX_MATIERES = COL_NOTES_END - COL_NOTES_START + 1

    ROW_MATIERE_HEADERS = 4
    ROW_FIRST_ELEVE = 5

    MATIERES = None

    def _to_float_or_none(self, val):
        if val is None or val == "/" or val == "":
            return None
        try:
            return float(val)
        except (TypeError, ValueError):
            return None

    def _detect_specialites(self, wb):
        specialites = []
        for sheet_name in wb.sheetnames:
            if sheet_name in self.SHEETS_IGNOREES:
                continue
            lv2 = self.SHEET_TO_LV2.get(sheet_name)
            if lv2:
                specialites.append((sheet_name, lv2))
        return specialites

    def _get_classrooms_for_lv2(self, lv2_value):
        from classroom.models import ClassRoom
        return (
            ClassRoom.objects
            .prefetch_related('students', 'matieres__sujet')
            .filter(classe__niveau='Troisième', lv2=lv2_value)
            .order_by('code')
        )

    def _get_matieres_labels(self, classroom, lv2_value):
        matieres = list(classroom.matieres.all().order_by_domain_and_coef(serie=""))
        labels = []
        for matiere in matieres:
            if matiere.sujet.label == "LVII":
                labels.append(lv2_value)
            else:
                labels.append(matiere.sujet.label)
        return labels

    def _build_notes_dataframe(self, classrooms, matieres_labels):
        nb_matieres = len(matieres_labels)
        rows = []

        for classroom in classrooms:
            students_data = classroom.reportcard_data(evals=self.EVALS_ANNUELLES, freeze=False, for_livret=True)

            for student_data in students_data:
                mat_values = list(student_data.get('matieres_data', {}).values())

                row = {'infos': student_data.get('student')}

                for i in range(nb_matieres):
                    val = self._to_float_or_none(mat_values[i].get('moy')) if i < len(mat_values) else None
                    row[f'mat_{i}'] = val

                # Totaux et moyennes globales renvoyés par student_reportcard_data
                row['total_notes'] = self._to_float_or_none(student_data.get('total_notes'))
                row['moyenne'] = self._to_float_or_none(student_data.get('moyenne'))
                row['moyenne1'] = self._to_float_or_none(student_data.get('moyenne1'))
                row['moyenne2'] = self._to_float_or_none(student_data.get('moyenne2'))
                row['moyenne3'] = self._to_float_or_none(student_data.get('moyenne3'))

                rows.append(row)

        return DataFrame(rows)

    def _write_sheet(self, ws, matieres_labels, df_notes):
        nb_matieres = len(matieres_labels)

        for i, label in enumerate(matieres_labels):
            ws.cell(row=self.ROW_MATIERE_HEADERS, column=self.COL_NOTES_START + i).value = label

        lookup = {}
        #print(df_notes.itertuples(index=False).__next__()._fields())
        for row_data in df_notes.itertuples(index=False):
            key = getattr(row_data, 'infos', None)
            if key:
                lookup[key.upper()] = row_data

        excel_row = self.ROW_FIRST_ELEVE
        while True:
            cell_b = ws.cell(row=excel_row, column=2).value
            if not cell_b:
                break

            key_excel = str(cell_b).strip().upper()
            row_data = lookup.get(key_excel)

            if row_data is None:
                excel_row += 1
                continue

            for i in range(nb_matieres):
                val = getattr(row_data, f'mat_{i}', None)

                ws.cell(
                    row=excel_row,
                    column=self.COL_NOTES_START + i
                ).value = None if (val != val) else val

            # Colonnes fixes de droite : Total Général + 4 moyennes
            ws.cell(row=excel_row, column=self.COL_TOTAL).value = self._to_float_or_none(row_data.total_notes)
            ws.cell(row=excel_row, column=self.COL_MOY_ANN).value = self._to_float_or_none(row_data.moyenne)
            ws.cell(row=excel_row, column=self.COL_MOY_T1).value = self._to_float_or_none(row_data.moyenne1)
            ws.cell(row=excel_row, column=self.COL_MOY_T2).value = self._to_float_or_none(row_data.moyenne2)
            ws.cell(row=excel_row, column=self.COL_MOY_T3).value = self._to_float_or_none(row_data.moyenne3)

            excel_row += 1

    def fill_bepc_livret(self, file):
        wb = load_workbook(file)

        specialites = self._detect_specialites(wb)

        if not specialites:
            return f"Aucune feuille de spécialité reconnue dans le fichier (attendu : {list(self.SHEET_TO_LV2.keys())})."

        for sheet_name, lv2_value in specialites:
            ws = wb[sheet_name]

            classrooms = list(self._get_classrooms_for_lv2(lv2_value))

            if not classrooms:
                continue

            matieres_labels = self._get_matieres_labels(classrooms[0], lv2_value) if not self.MATIERES else self.MATIERES

            nb_matieres = len(matieres_labels)
            if nb_matieres > self.MAX_MATIERES:
                raise ValueError(
                    f"Feuille {sheet_name} : {nb_matieres} matières détectées, "
                    f"mais seulement {self.MAX_MATIERES} colonnes disponibles (C→AF)."
                )

            df_notes = self._build_notes_dataframe(classrooms, matieres_labels)

            self._write_sheet(ws, matieres_labels, df_notes)

        final_buffer = BytesIO()
        wb.save(final_buffer)
        final_buffer.seek(0)

        return final_buffer

    def get(self, *args, **kwargs):
        return render(self.request, self.template_name, context={'title': self.title, 'livret': True})

    def post(self, *args, **kwargs):
        file = self.request.FILES.get('file')
        if file:
            result =  self.fill_bepc_livret(file)
            if isinstance(result, str):
                message(self.request, result, msg_type='error')
            else:
                response = HttpResponse(result.read(),
                                        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
                response['Content-Disposition'] = f'attachment; filename={file.name[:-5]}_REMPLI.xlsx'
                return response
        return render(self.request, self.template_name, context={'title': self.title, 'livret': True})


@logged_user_view
def competences(request, evl: int):
    compt, compt1 = request.POST['competences'], request.POST['competences1']
    if compt:
        compt1 = compt
    elif compt1:
        compt = compt1
    classroom = ClassRoom.objects.all()[0]
    data = {'classroom': classroom, 'enseignement': None, 'eval': evl, "request": request, 'trim': True,
            'compts': (compt, compt1)}
    marks_form = MarksForm(context=data, method="GET")
    return render(request, "competences.html", {"marks_form": marks_form, 'evl': evl})


class TLevelMarksEdit(LoggedUserView):
    template_name = "level_marks_form.html"
    title = "Remplissage des Notes trimestrielles par niveau"

    def get(self, *args, **kwargs):
        niveau, did, evl = self.request.GET['classroom'], self.request.GET["matiere_level"], int(self.request.GET["eval"])
        evl_in = (([1, 2], [3, 4])[evl == 2], [5, 6])[evl == 3]
        result = MarksEdit.check_period(self, evl_in, trim=True)
        if result == 0:
            data, matiere = LevelMarksEdit.get_object(niveau=niveau, enseignement_id=did, evaluation=evl,
                                                      user=self.request.user, request=self.request, trim=True)
            level_marks_form = LevelMarksForms(context=data, method="GET")
            context = {"title": f"{self.title}", "level_marks_form": level_marks_form, "evalx": evl_in, 'trim': True,
                       "matiere": matiere, "niveau": niveau, "error": False, 'evl': evl}
        else:
            context = {"admin": result[0], "error": True, "info": result[1], "title": self.title}
        return render(self.request, self.template_name, context)

    def post(self, *args, **kwargs):
        niveau, did, evl = self.request.POST['classroom'], self.request.POST["matiere_level"],\
            int(self.request.POST["eval"])
        evl_in = (([1, 2], [3, 4])[evl == 2], [5, 6])[evl == 3]
        data, matiere = LevelMarksEdit.get_object(niveau=niveau, enseignement_id=did, evaluation=evl,
                                                  user=self.request.user, request=self.request, trim=True)
        level_marks_form = LevelMarksForms(context=data, method="POST")
        context = {"title": f"{self.title}", "level_marks_form": level_marks_form, "evalx": evl_in,
                   "matiere": matiere, "niveau": niveau, 'trim': True, 'evl': evl}
        if level_marks_form.level_marks_form[0].is_valid():
            if level_marks_form.isvalid():
                if data['with_competences']:
                    compt = level_marks_form.level_marks_form[0].cleaned_data["competences"]
                    compt1 = level_marks_form.level_marks_form[0].cleaned_data["competences1"]
                else:
                    compt, compt1 = None, None
                x = level_marks_form.save((compt, compt1), term_index=evl)
                y = LevelMarksForms.marks_check(ens=data["enseignements"], evl=evl_in)
                if x:
                    if not y:
                        message(self.request, "Les données ont été enregistrées avec succès, aucune note enregistrée.")
                    else:
                        message(self.request, "Les données ont été enregistrées avec succès.")
                else:
                    message(self.request, "Aucune modification effectuée.", msg_type="warning")
                context['level_marks_form'] = None
            else:
                message(self.request, "Les notes doivent être comprises entre 0 et 20", msg_type="warning")
        else:
            message(self.request, "Veuillez entrer les compétences.", msg_type="warning")
        response = render(self.request, self.template_name, context)
        response['HX-Trigger'] = 'AJAXMessages'
        return response

    @classmethod
    def get_object(cls, niveau, enseignement_id, evaluation, user):
        staff_member = Personnel.objects.get(user_id=user.id)
        enseignements = staff_member.rapporteur.all().filter(matiere__sujet_id=enseignement_id,
                                                             classroom__classe__niveau=niveau)
        data = {"enseignements": enseignements, "eval": evaluation}
        return data


class TLevelMarks(LoggedUserView):
    template_name = "level_marks_edit.html"
    title = "Remplissage des Notes trimestrielles par niveau"

    def get(self, *args, **kwargs):
        from archives.models import year_is_locked
        if year_is_locked(self.request.user.school):
            return render(self.request, "404.html", {'year_is_locked': True})
        msg, enseignements = Marks.check(self)
        if msg:
            context = {'title': self.title, 'msg': msg}
        else:
            select_form = SelectForm(context={"request": self.request, 'trim': True, 'enseignements': enseignements,
                                              'level': True})
            context = {'title': self.title, 'select_form': select_form, 'trim': True}
        return render(self.request, self.template_name, context)

    def post(self, *args, **kwargs):
        msg, enseignements = Marks.check(self)
        if msg:
            context = {'title': self.title, 'msg': msg}
        else:
            select_form = SelectForm(self.request.POST, context={"request": self.request, 'trim': True,
                                                                 'enseignements': enseignements, 'level': True})
            context = {'title': self.title, 'select_form': select_form, 'trim': True}
        return render(self.request, self.template_name, context)


class LevelMarksEdit(LoggedUserView):
    template_name = "level_marks_form.html"
    title = "Remplissage des Notes par niveau"

    def get(self, *args, **kwargs):
        niveau, did, evl = self.request.GET['classroom'], self.request.GET["matiere_level"], int(self.request.GET["eval"])
        result = MarksEdit.check_period(self, (evl,))
        if result == 0:
            data, matiere = LevelMarksEdit.get_object(niveau=niveau, enseignement_id=did, evaluation=evl,
                                                      user=self.request.user, request=self.request)
            level_marks_form = LevelMarksForms(context=data, method="GET")
            context = {"title": f"{self.title}", "level_marks_form": level_marks_form, "eval": evl, 'trim': False,
                       "matiere": matiere, "niveau": niveau, "error": False}
        else:
            context = {"admin": result[0], "error": True, "info": result[1], "title": self.title}
        return render(self.request, self.template_name, context)

    def post(self, *args, **kwargs):
        niveau, did, evl = self.request.POST['classroom'], self.request.POST["matiere_level"],\
            int(self.request.POST["eval"])
        data, matiere = LevelMarksEdit.get_object(niveau=niveau, enseignement_id=did, evaluation=evl,
                                                  user=self.request.user, request=self.request)
        level_marks_form = LevelMarksForms(context=data, method="POST")
        context = {"title": f"{self.title}", "level_marks_form": level_marks_form, "eval": evl, 'trim': False,
                   "matiere": matiere, "niveau": niveau}
        if level_marks_form.level_marks_form[0].is_valid():
            if level_marks_form.isvalid():
                if data['with_competences']:
                    compt = level_marks_form.level_marks_form[0].cleaned_data["competences"]
                else:
                    compt = None
                x = level_marks_form.save((compt,), sequence=evl)
                y = LevelMarksForms.marks_check(ens=data["enseignements"], evl=evl)
                if x:
                    if not y:
                        message(self.request, "Les données ont été enregistrées avec succès, aucune note enregistrée.")
                    else:
                        message(self.request, "Les données ont été enregistrées avec succès.")
                else:
                    message(self.request, "Aucune modification effectuée.", msg_type="warning")
                context['level_marks_form'] = None
            else:
                message(self.request, "Les notes doivent être comprises entre 0 et 20", msg_type="warning")
        else:
            message(self.request, "Veuillez entrer les compétences.", msg_type="warning")
        response = render(self.request, self.template_name, context)
        response['HX-Trigger'] = 'AJAXMessages'
        return response

    @classmethod
    def get_object(cls, niveau, enseignement_id, evaluation, user, request, trim=False):
        staff_member = Personnel.objects.get(user_id=user.id)
        enseignements = staff_member.rapporteur.select_related('matiere__sujet', 'classroom__classe').\
            filter(matiere__sujet_id=enseignement_id, classroom__classe__niveau=niveau)
        data = {"enseignements": enseignements, "eval": evaluation, 'request': request, 'trim': trim,
                'with_competences': request.user.school.with_competences}
        matiere = enseignements[0].matiere.sujet.label
        matiere = (f"d'{matiere}", f"de {matiere}")[matiere[0] not in ["A", "E", "I", "H", "0", "U", "Y"]]
        return data, matiere


class LevelMarks(LoggedUserView):
    template_name = "level_marks_edit.html"
    title = "Remplissage des Notes par niveau"

    def get(self, *args, **kwargs):
        from archives.models import year_is_locked
        if year_is_locked(self.request.user.school):
            return render(self.request, "404.html", {'year_is_locked': True})
        msg, enseignements = Marks.check(self)
        if msg:
            context = {'title': self.title, 'msg': msg}
        else:
            select_form = SelectForm(context={"request": self.request, 'trim': False, 'enseignements': enseignements,
                                              'level': True})
            context = {'title': self.title, 'select_form': select_form}
        return render(self.request, self.template_name, context)

    def post(self, *args, **kwargs):
        msg, enseignements = Marks.check(self)
        if msg:
            context = {'title': self.title, 'msg': msg}
        else:
            select_form = SelectForm(self.request.POST, context={"request": self.request, 'trim': False,
                                                                 'enseignements': enseignements, 'level': True})
            context = {'title': self.title, 'select_form': select_form}
        return render(self.request, self.template_name, context)


class TrimesterMarksEdit(LoggedUserView):
    template_name = "marks_form.html"
    title = "Remplissage des Notes trimestrielles"

    def get(self, *args, **kwargs):
        cid, did, evl = self.request.GET["classroom"], self.request.GET["matiere"], int(self.request.GET["eval"])
        evl_in = (([1, 2], [3, 4])[evl == 2], [5, 6])[evl == 3]
        result = MarksEdit.check_period(self, evl_in, trim=True)
        if result == 0:
            data, matiere = MarksEdit.get_object(classroom_id=cid, enseignement_id=did, evaluation=evl,
                                                 request=self.request, trim=True)
            marks_form = MarksForm(context=data, method="GET")
            context = {"title": f"{self.title}", "marks_form": marks_form, "matiere": matiere, 'evalx': evl_in,
                       "classe": data["classroom"].code, "error": False, 'trim': True, 'evl': evl}
        else:
            context = {"admin": result[0], "error": True, "info": result[1], "title": self.title}
        return render(self.request, self.template_name, context)

    def post(self, *args, **kwargs):
        cid, did, evl = self.request.POST["classroom"], self.request.POST["matiere"], int(self.request.POST["eval"])
        evl_in = (([1, 2], [3, 4])[evl == 2], [5, 6])[evl == 3]
        data, matiere = MarksEdit.get_object(classroom_id=cid, enseignement_id=did, evaluation=evl,
                                             request=self.request, trim=True)
        marks_form = MarksForm(self.request.POST or None, context=data, method="POST")
        context = {"title": f"{self.title}", "marks_form": marks_form, 'evalx': evl_in, "matiere": matiere,
                   "classe": data["classroom"].code, 'trim': True, 'evl': evl}
        if marks_form.is_valid():
            if marks_form.isvalid():
                if data['with_competences']:
                    compts = (marks_form.cleaned_data["competences"], marks_form.cleaned_data["competences1"])
                else:
                    compts = (None, None)

                x = marks_form.save(compts, term_index=evl)
                y = MarksForm.marks_check(ens=data["enseignement"], evl=evl_in)
                if x:
                    if not y:
                        message(self.request, "Les données ont été enregistrées avec succès, aucune note enregistrée.")
                    else:
                        message(self.request, "Les données ont été enregistrées avec succès.")
                else:
                    message(self.request, "Aucune modification effectuée.", msg_type="warning")
                context['marks_form'] = None
            else:
                message(self.request, "Les notes doivent être comprises entre 0 et 20", msg_type="warning")
        else:
            message(self.request, "Veuillez entrer les compétences.", msg_type="warning")
        response = render(self.request, self.template_name, context)
        response['HX-Trigger'] = 'AJAXMessages'
        return response


class TrimesterMarks(LoggedUserView):
    template_name = "edit_marks.html"
    title = "Remplissage des Notes trimestrielles"

    def get(self, *args, **kwargs):
        from archives.models import year_is_locked
        if year_is_locked(self.request.user.school):
            return render(self.request, "404.html", {'year_is_locked': True})
        msg, enseignements = Marks.check(self)
        if msg:
            context = {'title': self.title, 'msg': msg}
        else:
            select_form = SelectForm(context={"request": self.request, 'trim': True, 'enseignements': enseignements})
            context = {'notes': True, 'title': self.title, 'select_form': select_form, 'trim': True}
        return render(self.request, self.template_name, context)

    def post(self, *args, **kwargs):
        msg, enseignements = Marks.check(self)
        if msg:
            context = {'title': self.title, 'msg': msg}
        else:
            select_form = SelectForm(self.request.POST,
                                     context={"request": self.request, 'trim': True, 'enseignements': enseignements})
            context = {'notes': True, 'title': self.title, 'select_form': select_form, 'trim': True}
        return render(self.request, self.template_name, context)


@logged_admin_view
def reload_period(request):
    periods = Period.objects.order_by("evalx")
    period_form = PeriodForm(context={'request': request, 'periods': periods})
    context = {"form": period_form}
    return render(request, "period_form.html", context)


class SetPeriods(LoggedAdminView):
    template_name = "set_periods.html"
    title = "Périodes de remplissage"

    def get(self, *args, **kwargs):
        from archives.models import year_is_locked
        if year_is_locked(self.request.user.school):
            return render(self.request, "404.html", {'year_is_locked': True})
        periods = Period.objects.order_by("evalx")
        period_form = PeriodForm(context={'request': self.request, 'periods': periods})
        context = {"form": period_form, "title": self.title, "periods": periods}
        return render(self.request, self.template_name, context)

    def post(self, *args, **kwargs):
        periods = Period.objects.order_by("evalx")
        period_form = PeriodForm(self.request.POST, context={'request': self.request, 'periods': periods})
        if period_form.is_valid():
            start, end = period_form.cleaned_data["start"], period_form.cleaned_data["end"]
            if start < end:
                period = Period.objects.get(evalx=period_form.cleaned_data["evalx"])
                ex_start, ex_end = period.start, period.end
                if ex_start != start or ex_end != end:
                    period.start = start
                    period.end = end
                    period.save()
                    message(self.request, "Modifications enregistrées avec succès.")
                else:
                    message(self.request, "Aucune modification effectuée.", msg_type="warning")
            else:
                message(self.request, "La date de début doit être inférieure à la date de fin.", msg_type="warning")
        context = {"form": period_form, "title": self.title, "periods": periods}
        return render(self.request, self.template_name, context)


class Marks(LoggedUserView):
    template_name = "edit_marks.html"
    title = "Remplissage des Notes"

    @classmethod
    def check(cls, self):
        staff_member = self.request.user.staff_member
        msg, enseignements = "", None
        if staff_member.rapporteur.exists():
            enseignements = staff_member.rapporteur.select_related('matiere__sujet', 'classroom')
        else:
            msg = "Vous n'êtes affecté à aucune salle de classe"
        return msg, enseignements

    def get(self, *args, **kwargs):
        from archives.models import year_is_locked
        if year_is_locked(self.request.user.school):
            return render(self.request, "404.html", {'year_is_locked': True})
        msg, enseignements = Marks.check(self)
        if msg:
            context = {'title': self.title, 'msg': msg}
        else:
            select_form = SelectForm(context={"request": self.request, 'trim': False, 'enseignements': enseignements})
            context = {'notes': True, 'title': self.title, 'select_form': select_form}
        return render(self.request, self.template_name, context)

    def post(self, *args, **kwargs):
        msg, enseignements = Marks.check(self)
        if msg:
            context = {'title': self.title, 'msg': msg}
        else:
            select_form = SelectForm(self.request.POST,
                                     context={"request": self.request, 'trim': False, 'enseignements': enseignements})
            context = {'notes': True, 'title': self.title, 'select_form': select_form}
        return render(self.request, self.template_name, context)


@logged_user_view
def classrooms_set(request):
    pg = int(request.GET.get('pg', 0))
    staff_member = request.user.staff_member
    if pg:
        enseignements = staff_member.enseignant.select_related('matiere__sujet', 'classroom')
    else:
        enseignements = staff_member.rapporteur.select_related('matiere__sujet', 'classroom')
    select_form = SelectForm(request.GET, context={"request": request, 'trim': False,
                                                   'enseignements': enseignements, 'pg': pg})
    return render(request, "classrooms.html", {"select_form": select_form})


@logged_user_view
def levels_set(request):
    staff_member = request.user.staff_member
    if staff_member.rapporteur.all().exists():
        enseignements = staff_member.rapporteur.select_related('matiere__sujet', 'classroom')
    select_form = SelectForm(request.GET, context={"request": request, 'trim': False, 'level': True,
                                                   'enseignements': enseignements})
    return render(request, "classrooms.html", {"select_form": select_form, 'level': True})


class MarksEdit(LoggedUserView):
    template_name = "marks_form.html"
    title = "Remplissage des Notes"

    def get(self, *args, **kwargs):
        cid, did, evl = self.request.GET["classroom"], self.request.GET["matiere"], int(self.request.GET["eval"])
        result = MarksEdit.check_period(self, (evl,))
        if result == 0:
            data, matiere = MarksEdit.get_object(classroom_id=cid, enseignement_id=did, evaluation=evl,
                                                 request=self.request)
            marks_form = MarksForm(context=data, method="GET")
            context = {"title": f"{self.title}", "marks_form": marks_form, "eval": evl, 'trim': False,
                       "matiere": matiere, "classe": data["classroom"].code, "error": False}
        else:
            context = {"admin": result[0], "error": True, "info": result[1], "title": self.title}
        return render(self.request, self.template_name, context)

    @classmethod
    def check_period(cls, instance, evl, trim=False):
        for evlx in evl:
            add = "cette évaluation"
            if trim:
                add = f"l'evaluation n° {evlx}"
            period = Period.objects.get(evalx=evlx)
            start, end = period.start, period.end
            plus = "veuillez contacter l'administrateur."
            if not start:
                if instance.request.user.is_min_admin:
                    return True, f"La période de remplissage pour {add} n'a pas encore été définie."
                else:
                    return False, f"La période de remplissage pour {add} n'a pas encore été définie, {plus}"
            else:
                if timezone.now() < start:
                    if instance.request.user.is_min_admin:
                        return True, f"La période de remplissage définie pour {add} n'a pas encore débutée."
                    else:
                        return False, f"La période de remplissage définie pour {add} n'a pas encore débutée, {plus}"
                elif timezone.now() > end:
                    if instance.request.user.is_min_admin:
                        return True, f"La période de remplissage définie pour {add} est déjà close."
                    else:
                        return False, f"La période de remplissage définie pour {add} est déjà close, {plus}"
        return 0

    @classmethod
    def get_object(cls, classroom_id, enseignement_id, evaluation, request, trim=False):
        classrooms = ClassRoom.objects.prefetch_related('students')
        classroom = get_object_or_404(classrooms, pk=classroom_id)
        enseignements = Enseignements.objects.select_related('matiere__sujet').filter(classroom_id=classroom_id)
        enseignement = get_object_or_404(enseignements, matiere__sujet_id=enseignement_id)
        data = {"classroom": classroom, "enseignement": enseignement, "eval": evaluation, 'request': request,
                'trim': trim, 'with_competences': request.user.school.with_competences}
        matiere = enseignement.matiere.sujet.label
        if matiere == "LVII":
            matiere = data["classroom"].lv2
        if matiere == "LVIII":
            matiere = data["classroom"].lv3
        matiere = (f"d'{matiere}", f"de {matiere}")[matiere[0] not in ["A", "E", "I", "H", "0", "U", "Y"]]
        return data, matiere

    def post(self, *args, **kwargs):
        cid, did, evl = self.request.POST["classroom"], self.request.POST["matiere"], int(self.request.POST["eval"])
        data, matiere = MarksEdit.get_object(classroom_id=cid, enseignement_id=did, evaluation=evl,
                                             request=self.request)
        marks_form = MarksForm(self.request.POST or None, context=data, method="POST")
        context = {"title": f"{self.title}", "marks_form": marks_form, "eval": evl, "matiere": matiere,
                   "classe": data["classroom"].code, 'trim': False}
        if marks_form.is_valid():
            if marks_form.isvalid():
                if data['with_competences']:
                    compt = marks_form.cleaned_data["competences"]
                else:
                    compt = None
                x = marks_form.save((compt,), sequence=evl)
                y = MarksForm.marks_check(ens=data["enseignement"], evl=evl)
                if x:
                    if not y:
                        message(self.request, "Les données ont été enregistrées avec succès, aucune note enregistrée.")
                    else:
                        message(self.request, "Les données ont été enregistrées avec succès.")
                else:
                    message(self.request, "Aucune modification effectuée.", msg_type="warning")
                context['marks_form'] = None
            else:
                message(self.request, "Les notes doivent être comprises entre 0 et 20", msg_type="warning")
        else:
            message(self.request, "Veuillez entrer les compétences.", msg_type="warning")
        response = render(self.request, self.template_name, context)
        response['HX-Trigger'] = 'AJAXMessages'
        return response


def get_classrooms(enseignements: django.db.models.QuerySet, clsrms: list):
    classrooms = list()
    for classroom in clsrms:
        if get_mat_and_evals(enseignements, classroom[0], checking=True) == 1:
            classrooms.append(classroom)
    return classrooms


def get_mat_and_evals(enseignements: django.db.models.QuerySet, classroom_id: int, checking=False):
    ens = enseignements.filter(classroom_id=classroom_id)
    evals = dict()
    matieres = list()
    matieres_to = list()
    for enseignement in ens:
        mat_evals = list()
        for i in (1, 2, 3, 4, 5, 6):
            check = MarksForm.marks_check(enseignement, i)
            if check:
                if checking:
                    return 1
                mat_evals.append((i, f"Évaluation {i}"))
        if mat_evals:
            matieres.append((enseignement.id, enseignement.matiere.sujet.label))
            evals[enseignement.id] = mat_evals
        matieres_to.append((enseignement.id, enseignement.matiere.sujet.label))
    return matieres, evals, matieres_to


def get_form_context(enseignements: django.db.models.QuerySet, periods, classroom_id=None):
    clsrms = list(enseignements.values_list('classroom__id', 'classroom__code').distinct())
    classrooms = get_classrooms(enseignements, clsrms)
    matieres, mat_evals, matieres_to = get_mat_and_evals(enseignements,
                                                         classroom_id if classroom_id else classrooms[0][0])
    return {
        'classrooms': classrooms,
        'matieres': matieres,
        "mat_evals": mat_evals,
        'periods': periods,
        'matieres_to': matieres_to
    }


class ReloadCopyForm(LoggedUserView):
    def post(self, *args, **kwargs):
        classroom_id = int(self.request.POST['classe'])
        rapport, enseignements = Marks.check(self)
        form_context = get_form_context(enseignements, MarksCopy.get_periods(), classroom_id=classroom_id)
        form_context['reload'], form_context['request'] = True, self.request
        context = {'marks_copy_form': MarksCopyForm(context=form_context)}
        return render(self.request, "marks_copy_to_and_from.html", context)


class ReloadCopyFormEvals(LoggedUserView):
    def post(self, *args, **kwargs):
        classroom_id = int(self.request.POST['classe'])
        rapport, enseignements = Marks.check(self)
        form_context = get_form_context(enseignements, MarksCopy.get_periods(), classroom_id=classroom_id)
        form_context['reloadm'], form_context['request'] = True, self.request
        context = {'marks_copy_form': MarksCopyForm(context=form_context)}
        return render(self.request, "marks_copy_form_from.html", context)


class MarksCopy(LoggedUserView):
    template_name = "marks_copy.html"
    title = "Reconduction de Notes"

    @classmethod
    def get_periods(cls):
        now = timezone.now()
        periods = Period.objects.filter(start__lte=now, end__gte=now).order_by('evalx')
        return [(period.evalx, f"Évaluation {period.evalx}") for period in periods] if periods else None

    def get(self, *args, **kwargs):
        context = {'title': self.title}
        periods = MarksCopy.get_periods()
        if periods:
            rapport, enseignements = Marks.check(self)
            if rapport:
                context['rapport'] = rapport
            else:
                form_context = get_form_context(enseignements, periods)
                context['marks_copy_form'] = MarksCopyForm(context=form_context)
        else:
            rapport = "Les plages de remplissages sont closes ou n'ont pas encore débutées."
            if not self.request.user.is_min_admin:
                rapport += " Veuillez contacter un administrateur."
            context['rapport'] = rapport
        return render(self.request, self.template_name, context)

    def post(self, *args, **kwargs):
        context = {'title': self.title}
        periods = MarksCopy.get_periods()
        if periods:
            rapport, enseignements = Marks.check(self)
            if rapport:
                context['rapport'] = rapport
            else:
                classroom_id = self.request.POST['classe']
                form_context = get_form_context(enseignements, periods, classroom_id)
                form_context['post'], form_context['request'] = True, self.request
                marks_copy_form = MarksCopyForm(self.request.POST, context=form_context)
                context['marks_copy_form'] = marks_copy_form
                if marks_copy_form.is_valid():
                    msg = marks_copy_form.copy_notes()
                    if msg == "Aucune note copiée.":
                        message(self.request, msg, msg_type="warning")
                    else:
                        message(self.request, msg)
        else:
            rapport = "Les plages de remplissages sont closes ou n'ont pas encore débutées."
            if not self.request.user.is_min_admin:
                rapport += " Veuillez contacter un administrateur."
            context['rapport'] = rapport
        return render(self.request, self.template_name, context)


class MarksCheck(LoggedAdminView):
    template_name = "check_marks.html"
    title = "Vérification Remplissage des Notes"

    def get(self, *args, **kwargs):
        check_form = CheckForm(context={"check": False})
        context = {"title": self.title, "check_form": check_form}
        return render(self.request, self.template_name, context)

    def post(self, *args, **kwargs):
        check_form = CheckForm(self.request.POST or None, context={"check": False})
        context = {"title": self.title, "check_form": check_form}
        return render(self.request, self.template_name, context)


@logged_admin_view
def check(request):
    if request.method == "POST":
        template_name = "check_result.html"
        clsrm = ClassRoom.objects.get(pk=request.POST["clsrm"])
        evl = request.POST["evl"]
        eval = (int(evl[0]), int(evl[1]))
        if 1 in eval:
            trim = "Premier Trimestre"
        elif 3 in eval:
            trim = "Deuxième Trimestre"
        else:
            trim = "Troisième Trimestre"
        result = MarksForm.cls_marks_check(classroom=clsrm, evl=int(evl[0]))
        result1 = MarksForm.cls_marks_check(classroom=clsrm, evl=int(evl[1]))
        for i in range(len(result)):
            result[i]['status1'] = result1[i]['status']
        info = f"État de remplissage des notes du {trim} en {clsrm.code}"
        context = {'result': result, 'eval': eval, 'info': info}
        return render(request, template_name, context)


class Bulletin(LoggedAdminView):
    template_name = "bulletin_form.html"
    title = "Bulletin Scolaire"

    def get(self, *args, **kwargs):
        context = {"title": self.title, "form": CheckForm(context={"transcript": True, 'request': self.request}),
                   "seuils": seuils_par_pk(ClassRoom.objects.all())}
        return render(self.request, self.template_name, context)

    def post(self, *args, **kwargs):
        clsrm, evl = int(self.request.POST["clsrm"]), int(self.request.POST["evl"])
        with_competences = True if ('checkbox' in self.request.POST.keys() and self.request.POST['checkbox'] == "on") else False
        try:
            seuil = float(self.request.POST.get("moyenne_min_admission"))
        except:
            seuil = None
        evl_in = ((((1, 2), (3, 4))[evl == 2], (5, 6))[evl == 3], (1, 2, 3, 4, 5, 6))[evl == 4]
        classroom = ClassRoom.objects.prefetch_related('matieres').get(pk=clsrm)
        if seuil:
            classroom.update_seuil(seuil)
        if not classroom.students.exists():
            return JsonResponse({
                'success': False,
                'message': f"Aucun élève en {classroom.code}."
            })
        rapport = "Certaines notes de "
        checks = [(evl_in[i], MarksForm.cls_marks_check(classroom, evl_in[i])) for i in range(len(evl_in))]
        for status in checks:
            i = 0
            for elt in status[1]:
                if not elt["status"]:
                    i = 1
                    break
            if i:
                rapport += f"l'évaluation n° {status[0]}"
            if rapport != "Certaines notes de " and status != checks[-1]:
                rapport += ", "
        if rapport != "Certaines notes de ":
            return JsonResponse({
                'success': False,
                'message': f"{rapport} n'ont pas été remplies en {classroom.code}."
            })
        else:
            classroom = (
                ClassRoom.objects.select_related('classe').
                prefetch_related('students__pere', 'students__mere', 'students__discipline', 'matieres__sujet').
                get(pk=clsrm)
            )
            from archives.models import ArchiveRef, DocType
            if classroom.classe.subsystem in ["ESG-EN", "EST-EN"]:
                trimestre = ((("FIRST TERM", "SECOND TERM")[evl == 2], "THIRD TERM")[evl == 3], "ANNUAL")[evl == 4]
                filename = f"{trimestre.title()} Report Card {classroom.code}.pdf"
            else:
                trimestre = ((("DU PREMIER TRIMESTRE", "DU DEUXIÈME TRIMESTRE")[evl == 2], "DU TROISIÈME TRIMESTRE")
                             [evl == 3], "ANNUEL")[evl == 4]
                filename = f"Bulletin Scolaire {trimestre.title()} {classroom.code}.pdf"
            doc_type = DocType.BULLETIN if (not with_competences or evl == 4) else DocType.BULLETIN_WITH_COMPETENCES
            ref = ArchiveRef(self.request.user.school, doc_type, classroom, user=self.request.user,
                             term_index=evl if evl != 4 else 0)
            hit = ref.response(filename)
            if hit:
                return hit
            data = classroom.reportcard_data(evl_in, with_competences, year=self.request.user.school.establishment_year)
            user = User.objects.select_related('school').get(id=self.request.user.id)
            data['school_data'] = user.school.school_to_dict()
            data['trimestre'], data['annee'], data['filename'] = trimestre, self.request.user.school.establishment_year, filename
            pdf = ReportCard(data=data)
            students = list(classroom.students.all().order_by("nom", "prenom"))
            nb = pdf.nb_pages                   # pages PAR élève
            ref.page_map = {s.id: [i*nb + 1, (i+1)*nb] for i, s in enumerate(students)}
            return pdf_response(pdf, filename, archive=ref)


class MarksReport(LoggedAdminView):
    template_name = "bulletin_form.html"
    title = "Relevé de Notes"

    def get(self, *args, **kwargs):
        form = CheckForm(context={'marks-report': True, 'all': True})
        context = {"title": self.title, "form": form, 'marks_report': True}
        return render(self.request, self.template_name, context)

    @staticmethod
    def build_pdf_or_reason(classroom, evl_in, annee, school, trimestre):
        """
        reason = check_notes(classroom, evl_in)
        if reason is not None:
            return reason  # -> sautée (ZIP) ou message d'erreur (une classe)
        """
        if not classroom.students.exists():
            return "Aucun élève dans cette salle de classe."
        data = classroom.marks_report_data(evl_in)
        data['school_data'], data['classe'] = school, classroom.code
        data['trimestre'], data['annee'], data['filename'], data['evalx'] = trimestre, annee,\
            f"Relevé de Notes {trimestre.title()} {classroom.code}.pdf", (f"E{evl_in[0]}", f"E{evl_in[1]}")
        return TMarksReport(data=data)

    def post(self, *args, **kwargs):
        evl = int(self.request.POST["evl"])
        evl_in = (((1, 2), (3, 4))[evl == 2], (5, 6))[evl == 3]
        trimestre = (("DU PREMIER TRIMESTRE", "DU DEUXIÈME TRIMESTRE")[evl == 2], "DU TROISIÈME TRIMESTRE")[evl == 3]

        annee = self.request.user.school.establishment_year
        school = User.objects.select_related('school').get(id=self.request.user.id).school
        selected = self.request.POST.get("clsrm")

        # -------- Cas "Toutes les classes" -> ZIP --------
        if selected == "__all__":
            classrooms = (
                ClassRoom.objects.select_related('classe').
                prefetch_related('students', 'matieres__sujet')
            )

            def build(clsrm):
                return self.build_pdf_or_reason(clsrm, evl_in, annee, school, trimestre)

            def namer(clsrm):
                return f"{clsrm.code} Relevé de Notes {trimestre.title()}.pdf"

            return zip_pdfs_response(
                build_pdf_for_classroom=build,
                classrooms=classrooms,
                zip_filename=f"Relevés de Notes {trimestre.title()} - Toutes les classes.zip",
                per_file_namer=namer,
            )

        # -------- Cas "une seule classe" --------
        classroom = (
            ClassRoom.objects.select_related('classe').
            prefetch_related('students', 'matieres__sujet').
            get(pk=int(selected))
        )
        result = self.build_pdf_or_reason(classroom, evl_in, annee, school, trimestre)
        if isinstance(result, str):
            return JsonResponse({'success': False, 'message': result})
        return pdf_response(result, result.data['filename'])


class SequentialMarksReport(LoggedAdminView):
    template_name = "bulletin_form.html"
    title = "Relevé de Notes Séquentiel"

    def get(self, *args, **kwargs):
        form = CheckForm(context={'marks-report': True, 'all': True, 'sequential': True})
        context = {"title": self.title, "form": form, 'marks_report': True, 'sequential': True}
        return render(self.request, self.template_name, context)

    @staticmethod
    def build_pdf_or_reason(classroom, evl_in, annee, school, trimestre):
        """
        reason = check_notes(classroom, evl_in)
        if reason is not None:
            return reason  # -> sautée (ZIP) ou message d'erreur (une classe)
        """
        if not classroom.students.exists():
            return "Aucun élève dans cette salle de classe."
        data = classroom.marks_report_data(evl_in, sequential=True)
        data['school_data'], data['classe'], data['sequential'] = school, classroom.code, True
        data['trimestre'], data['annee'], data['filename'], data['evalx'] = trimestre, annee,\
            f"Relevé de Notes {trimestre.title()} {classroom.code}.pdf", (f"E{evl_in[0]}", )
        return TMarksReport(data=data)

    def post(self, *args, **kwargs):
        evl = int(self.request.POST["evl"])
        evl_in = (evl, )
        trimestre = f"DE L'ÉVALUATION {evl}"

        annee = self.request.user.school.establishment_year
        school = User.objects.select_related('school').get(id=self.request.user.id).school
        selected = self.request.POST.get("clsrm")

        # -------- Cas "Toutes les classes" -> ZIP --------
        if selected == "__all__":
            classrooms = (
                ClassRoom.objects.select_related('classe').
                prefetch_related('students', 'matieres__sujet')
            )

            def build(clsrm):
                return self.build_pdf_or_reason(clsrm, evl_in, annee, school, trimestre)

            def namer(clsrm):
                return f"{clsrm.code} Relevé de Notes {trimestre.title()}.pdf"

            return zip_pdfs_response(
                build_pdf_for_classroom=build,
                classrooms=classrooms,
                zip_filename=f"Relevés de Notes Évaluation {evl} - Toutes les classes.zip",
                per_file_namer=namer,
            )

        # -------- Cas "une seule classe" --------
        classroom = (
            ClassRoom.objects.select_related('classe').
            prefetch_related('students', 'matieres__sujet').
            get(pk=int(selected))
        )
        result = self.build_pdf_or_reason(classroom, evl_in, annee, school, trimestre)
        if isinstance(result, str):
            return JsonResponse({'success': False, 'message': result})
        return pdf_response(result, result.data['filename'])


class ExamReport(LoggedAdminView):
    template_name = "bulletin_form.html"
    title = "Procès Verbal"

    def get(self, *args, **kwargs):
        form = CheckForm(context={'transcript': True, 'all': True})
        context = {"title": self.title, "form": form, 'marks_report': True,
                   "seuils": seuils_par_pk(ClassRoom.objects.all())}
        return render(self.request, self.template_name, context)

    # Construit le PDF d'UNE classe, ou renvoie la RAISON de saut (str).
    @staticmethod
    def build_pdf_or_reason(classroom, evl_in, pv_ordered, annee, school, trimestre):
        reason = check_notes(classroom, evl_in)
        if reason is not None:
            return reason  # -> sautée (ZIP) ou message d'erreur (une classe)

        if evl_in == (1, 2, 3, 4, 5, 6):
            champs_students = 'students__enrollments'
            annual = True
            mentions = True
            year = school.establishment_year
        else:
            annual = False
            mentions = False
            year = None
            champs_students = 'students'
        classroom = (
            ClassRoom.objects.select_related('classe')
            .prefetch_related(champs_students, 'matieres')
            .get(pk=classroom.pk)
        )
        filename = f"Procès Verbal {trimestre.title()} {classroom.code}.pdf"
        data = classroom.marks_report_data(evl_in, pv=True, pv_ordered=pv_ordered, annual=annual, mentions=mentions,
                                           year=year)
        data['school_data'] = school
        data['trimestre'], data['annee'], data['filename'], data['annual'] = (
            trimestre, annee, filename, annual
        )
        return ExamRecord('P' if not annual else 'L', data=data)

    def post(self, *args, **kwargs):
        from archives.models import ArchiveRef, DocType
        evl = int(self.request.POST["evl"])
        pv_ordered = 'checkbox' in self.request.POST.keys()
        try:
            seuil = float(self.request.POST.get("moyenne_min_admission"))
        except:
            seuil = None
        evl_in = ((((1, 2), (3, 4))[evl == 2], (5, 6))[evl == 3], (1, 2, 3, 4, 5, 6))[evl == 4]
        trimestre = ((("DU PREMIER TRIMESTRE", "DU DEUXIÈME TRIMESTRE")[evl == 2],
                      "DU TROISIÈME TRIMESTRE")[evl == 3], "ANNUEL")[evl == 4]

        annee = self.request.user.school.establishment_year
        school = User.objects.select_related('school').get(id=self.request.user.id).school
        selected = self.request.POST.get("clsrm")

        # -------- Cas "Toutes les classes" -> ZIP --------
        if selected == "__all__":
            classrooms = (
                ClassRoom.objects.prefetch_related('matieres').order_by_niveau()
            )

            def build(clsrm):
                return self.build_pdf_or_reason(
                    clsrm, evl_in, pv_ordered, annee, school, trimestre
                )

            def archive_for(clsrm):
                return ArchiveRef(self.request.user.school, DocType.PV, clsrm, user=self.request.user,
                                  term_index=evl if evl != 4 else 0)

            def namer(clsrm):
                return f"{clsrm.code} Procès Verbal {trimestre.title()}.pdf"

            return zip_pdfs_response(
                build_pdf_for_classroom=build,
                classrooms=classrooms,
                zip_filename=f"Procès Verbaux {'Annuels' if trimestre == 'ANNUEL' else trimestre.title()} - Toutes les classes.zip",
                per_file_namer=namer,
                archive_for=archive_for,
            )

        # -------- Cas "une seule classe" --------
        classroom = ClassRoom.objects.prefetch_related('matieres', 'students').get(pk=int(selected))
        classroom.update_seuil(seuil)
        archive = ArchiveRef(self.request.user.school, DocType.PV, classroom, user=self.request.user,
                             term_index=evl if evl != 4 else 0)
        hit = archive.response(f"Procès Verbal {trimestre.title()} {classroom.code}.pdf")
        if hit:
            return hit
        result = self.build_pdf_or_reason(classroom, evl_in, pv_ordered, annee, school, trimestre)
        if isinstance(result, str):
            # notes incomplètes -> message d'erreur
            return JsonResponse({'success': False, 'message': result})
        # result est l'objet ExamRecord ; son filename a été mis dans data.
        return pdf_response(result, result.data['filename'], archive=archive)


class TableauHonneur(LoggedAdminView):
    template_name = "bulletin_form.html"
    title = "Tableau d'Honneur"

    def get(self, *args, **kwargs):
        form = CheckForm(context={'transcript': True, 'all': True})
        context = {"title": self.title, "form": form, 'marks_report': True, 'tableau': True}
        return render(self.request, self.template_name, context)

    @staticmethod
    def build_pdf_or_reason(classroom, evl_in, annee, school, trimestre):
        reason = check_notes(classroom, evl_in, pv=True, trim=trimestre)
        if isinstance(reason, str):
            return reason  # -> sautée (ZIP) ou message d'erreur (une classe)
        data = reason
        data['school_data'], data['classe'] = school, classroom.code
        data['trimestre'], data['annee'] = trimestre, annee
        return TableaudHonneur(data=data)

    def post(self, *args, **kwargs):
        evl = int(self.request.POST["evl"])
        evl_in = ((((1, 2), (3, 4))[evl == 2], (5, 6))[evl == 3], (1, 2, 3, 4, 5, 6))[evl == 4]
        trimestre = ((("DU PREMIER TRIMESTRE", "DU DEUXIÈME TRIMESTRE")[evl == 2], "DU TROISIÈME TRIMESTRE")
                     [evl == 3], "ANNUELLE")[evl == 4]

        annee = self.request.user.school.establishment_year
        school = User.objects.select_related('school').get(id=self.request.user.id).school
        selected = self.request.POST.get("clsrm")

        # -------- Cas "Toutes les classes" -> ZIP --------
        if selected == "__all__":
            classrooms = (
                ClassRoom.objects.select_related('classe').
                prefetch_related('students', 'matieres')
            )

            def build(clsrm):
                return self.build_pdf_or_reason(clsrm, evl_in, annee, school, trimestre)

            def namer(clsrm):
                return f"{clsrm.code} Tableaux d'honneur {'Annuels' if trimestre == 'ANNUELLE' else trimestre.title()}.pdf"

            return zip_pdfs_response(
                build_pdf_for_classroom=build,
                classrooms=classrooms,
                zip_filename=f"Tableaux dHonneur {'Annuels' if trimestre == 'ANNUELLE' else trimestre.title()} - Toutes les classes.zip",
                per_file_namer=namer,
            )

        # -------- Cas "une seule classe" --------
        classroom = ClassRoom.objects.prefetch_related('students', 'matieres').get(pk=int(selected))
        result = self.build_pdf_or_reason(classroom, evl_in, annee, school, trimestre)
        if isinstance(result, str):
            return JsonResponse({'success': False, 'message': result})
        filename = f"Tableaux d'honneur {'Annuels' if trimestre == 'ANNUELLE' else trimestre.title()} {classroom.code}.pdf"
        return pdf_response(result, filename)


GREY1 = (232, 236, 242)
GREY = (242, 240, 236)
GREY_FOOTER   = (122, 134, 148)


class TableaudHonneur(FPDF):

    def __init__(self, *args, **kwargs):
        super().__init__()
        self.add_font('inter', '', settings.INTER_REGULAR)
        self.add_font('inter', 'I', settings.INTER_ITALIC)
        self.add_font('inter', 'B', settings.INTER_BOLD)
        self.add_font('inter', 'BI', settings.INTER_BOLDITALIC)
        self.set_font('inter', '', 8)
        self.data = kwargs.pop('data')
        self.school = self.data['school_data']
        if self.school.cachets_numeriques.get('honor_table', True):
            try:
                self._cachet_bytes = stamp_bytes(self.school.cachet)
                self._visa_bytes = stamp_bytes(self.school.visa)
            except Exception:
                pass
        else:
            self._cachet_bytes = None
            self._visa_bytes = None
        self.decoration = "static/image/decoration.png"
        self.draw_tables()

    def draw_tables(self):
        is_not_modulo2 = len(self.data['students']) % 2 != 0
        j = int(len(self.data['students']) / 2)
        if is_not_modulo2:
            j += 1
        for i in range(j):
            self.add_page()
            filigrane(self, opacity=0.2)
            filigrane(self, y=218.5, opacity=0.2)
            if i == j -1 and is_not_modulo2:
                end = len(self.data['students'])
            else:
                end = (i * 2) + 2
            x, y, y_img, y_deco, y_stamp = 6, 20, 14, -28, 105
            for student in self.data['students'][i * 2:end]:
                self.image(self.decoration, x=6, y=y_deco, w=198, keep_aspect_ratio=True)
                self.set_xy(x, y)
                base_header(self, y_img=y_img)
                self.ln()
                self.set_font('inter', 'B', 25)
                #self.set_fill_color(75)
                self.set_text_color(255, 215, 0)
                self.cell(w=140, h=15, text="TABLEAU D'HONNEUR", fill=True, center=True, align="C")
                #self.set_fill_color(255)
                self.set_text_color(0)
                self.set_font('inter', '', 9)
                self.ln()
                texte = (f"\n      L'élève **{student['nom']}** de la classe de **{self.data['classe']}** a obtenu(e) "
                         f"**{student['moyenne']}** comme moyenne {self.data['trimestre'].lower()} de l'année scolaire "
                         f"**{self.data['annee']}**, en étant classé **{student['rang']}**. Ce résultat témoigne d'un travail "
                         f"remarquable et d'un engagement vers la quête de l'excellence scolaire.\n      En foi de quoi le "
                         f"présent **TABLEAU D'HONNEUR** lui est remis pour servir et valoir ce que de droit.")
                self.multi_cell(w=198, h=5, align='L', center=True, text=texte, markdown=True)
                self.ln()
                self.ln()
                if self._cachet_bytes and self._visa_bytes:
                    dy = self.get_y()
                    self.set_text_color(200, 30, 45)
                    self.set_x(204 - self.get_string_width(f"Fait à {self.school.localite}, le "))
                    self.cell(0, 5, align='L', text=f"**{datetime.date.today():%d/%m/%Y}**", markdown=True)
                    self.set_text_color(0)
                    self.set_xy(6, dy)
                self.cell(w=198, h=5, align='R', text=f"Fait à {self.school.localite}, le --                          --",
                          markdown=True)
                self.ln()
                self.cell(w=188, h=10, align='R', text=f"**Le {self.school.chef}**", markdown=True)
                paste_stamp(self, self._cachet_bytes, x=120, y=y_stamp, w=40)
                paste_stamp(self, self._visa_bytes, x=155, y=y_stamp + 15, w=50)
                y += 148.5
                y_img += 148.5
                y_deco += 148.5
                y_stamp += 148.5
            self.dashed_line(x1=0, y1=148.5, x2=210, y2=148.5)

class ExamRecord(FPDF):

    def __init__(self, orientation, *args, **kwargs):
        super().__init__(orientation=orientation)
        self.add_font('inter', '', settings.INTER_REGULAR)
        self.add_font('inter', 'I', settings.INTER_ITALIC)
        self.add_font('inter', 'B', settings.INTER_BOLD)
        self.add_font('inter', 'BI', settings.INTER_BOLDITALIC)
        self.alias_nb_pages()
        self.set_margins(6, 6, 6)
        self.set_auto_page_break(auto=True, margin=6)
        self.set_font('inter', '', 8)
        self.data = kwargs.pop('data')
        self.school = self.data['school_data']
        self.add_page()
        base_header(self, mode=orientation)
        base_infos(self, f"PROCÈS VERBAL {self.data['trimestre']}", self.data['effectif'], self.data['filles'],
                   self.data['garcons'], self.data['redoublants'], self.data['label'], mode=orientation, year=self.data['annee'])
        self.students_results()

    def students_results(self):
        self.ln()
        self.set_font_size(8)
        col_widths = [10, 22, 88, 11, 11, 17, 14, 11, 14]
        header = ["N°", "Matricule", "Nom(s) et Prénom(s)", "Sexe", "Red?", "Moyenne", "Rang", "Côte", "Appr"]
        if self.data['annual']:
            col_widths = (9, 18, 75, 9, 9, 11, 11, 11, 11, 14, 30, 33, 34)
            header = ["N°", "Matricule", "Nom(s) et Prénom(s)", "Sexe", "Red?", "Moy1", "Moy2", "Moy3", "Moy", "Rang",
                      "Mérite", "Conduite", "Décision"]

        table = Table(self, line_height=5, col_widths=col_widths, text_align="CENTER", markdown=True,
                      repeat_headings=TableHeadingsDisplay.ON_TOP_OF_EVERY_PAGE)

        th = table.row()
        self.set_fill_color(*GREY)
        for head in header:
            th.cell(f"**{head}**")

        self.set_fill_color(0)
        if self.data['annual']:
            w = 285
            students = self.data['students_data']
            divergents = 0
            for i, student in enumerate(students):
                sexe = student['student']['sexe']
                row = table.row()
                row.cell(f"{i + 1}")
                row.cell(f"{student['student']['matricule']}")
                row.cell(student['student']['nom'], align='L')
                row.cell(sexe)
                row.cell(student['student']['statut'])
                row.cell(f"{student['moy1']}" if student['moy1'] else "/")
                row.cell(f"{student['moy2']}" if student['moy2'] else "/")
                row.cell(f"{student['moy3']}" if student['moy3'] else "/")
                row.cell(f"**{student['moyenne']}**" if student['moyenne'] else "**/**")
                row.cell(f"**{student['rang']}**")
                row.cell(student['merite'], align="L")
                row.cell(student['conduite'], align="L")
                self.set_font("inter", 'B', 8)
                decision = student['decision']
                next_cls = (" → " if decision in ["Promu", "Promue"] else " • ") + student['next'].code if student['next'] and decision in ("Promu", "Promue", "Redouble") else ""
                if student['divergente']:
                    divergents += 1
                    plus = 1 if decision in ["Promu", "Promue"] else -1
                    self.data['nbr'] += plus
                    if sexe == 'F':
                        self.data['nbfr'] += plus
                    else:
                        self.data['nbgr'] += plus
                    self.set_text_color(10, 61, 98)
                    row.cell(f"{decision}{next_cls}*", align="L")
                    self.set_text_color(0)
                else:
                    row.cell(f"{decision}{next_cls}", align="L")
                self.set_font("inter", '', 8)
            if divergents:
                self.data['taux'] = formated_float((self.data['nbr'] / self.data['effectif']) * 100) if self.data['effectif'] else 0
                self.data['pcf'] = formated_float((self.data['nbfr'] / self.data['filles']) * 100) if self.data['filles'] else 0
                self.data['pcg'] = formated_float((self.data['nbgr'] / self.data['garcons']) * 100) if self.data['garcons'] else 0
            table.render()
        else:
            w = 198
            students = self.data['students_data']
            for i, student in enumerate(students):
                row = table.row()
                row.cell(f"{i + 1}")
                row.cell(f"{student['student']['matricule']}")
                row.cell(student['student']['nom'], align='L')
                row.cell(student['student']['sexe'])
                row.cell(student['student']['statut'])
                row.cell(f"{student['moyenne']}" if student['moyenne'] else "/")
                row.cell(student['rang'])
                row.cell(student['cote'])
                row.cell(student['appr'], align='L')
            table.render()
        self.ln(2)
        self.cell(w / 2, 5, f"Taux de participation : **{self.data['ppt']}% ({self.data['nbe']} / {self.data['effectif']})**", markdown=True)
        self.cell(w / 4, 5, f"Filles : **{self.data['ppf']}% ({self.data['nbfe']} / {self.data['filles']})**" if self.data['ppf'] else "Filles : **/**", markdown=True)
        self.cell(w / 4, 5, f"Garçons : **{self.data['ppg']}% ({self.data['nbge']} / {self.data['garcons']})**"  if self.data['ppg'] else "Garçons : **/**", markdown=True)
        self.ln()
        self.cell(w / 2, 5, f"Taux de réussite : **{self.data['taux']}% ({self.data['nbr']} / {self.data['nbe']})**" if self.data['taux'] else "Taux de réussite : **/**", markdown=True)
        self.cell(w / 4, 5, f"Filles : **{self.data['pcf']}% ({self.data['nbfr']} / {self.data['nbfe']})**" if self.data['pcf'] else "Filles : **/**", markdown=True)
        self.cell(w / 4, 5, f"Garçons : **{self.data['pcg']}% ({self.data['nbgr']} / {self.data['nbge']})**" if self.data['pcg'] else "Garçons : **/**", markdown=True)
        self.ln()
        self.cell(0, 5, f"[Min - Max] : **{self.data['min_max']}**", markdown=True)
        self.ln(10)
        self.cell(w - 15, 5, f"Fait à {self.school.localite}, le _________________________", align="R")
        self.ln()
        self.cell(w - 30, 5, "**Signature**", align="R", markdown=True)

    def footer(self):
        if not self.data['annual']:
            LINE = (6, 291, 204, 291)
            w = 99
        else:
            w = 142.5
            LINE = (6, 204, 291, 204)
        self.set_y(-6)
        self.set_draw_color(230, 235, 240)
        self.set_text_color(*GREY_FOOTER)
        self.set_line_width(0.2)
        self.line(*LINE)
        self.set_font('inter', 'I', 7)
        self.cell(w, 6, f"Document généré par Oméga School Manager", align='L')
        self.cell(w, 6, f"PROCÈS VERBAL {self.data['trimestre'].title()} • {self.data['label']} • Page "
                          f"{self.page_no()}/{{nb}}", align='R')


class TMarksReport(FPDF):

    def __init__(self, *args, **kwargs):
        super().__init__(orientation='L')
        self.add_font('inter', '', settings.INTER_REGULAR)
        self.add_font('inter', 'I', settings.INTER_ITALIC)
        self.add_font('inter', 'B', settings.INTER_BOLD)
        self.add_font('inter', 'BI', settings.INTER_BOLDITALIC)
        self.alias_nb_pages()
        self.set_margins(6, 6, 6)
        self.set_auto_page_break(auto=True, margin=6)
        self.set_font('inter', '', 8)
        self.data = kwargs.pop('data')
        self.school = self.data['school_data']
        self.add_page()
        base_header(self, mode='Pa')
        base_infos(self, f"RELEVÉ DE NOTES {self.data['trimestre']}", self.data['effectif'], self.data['filles'],
                   self.data['garcons'], self.data['redoublants'], self.data['label'], mode='Pa', year=self.data['annee'])
        if self.data.get('sequential'):
            self.sequential_marks_table()
        else:
            self.marks_table()

    def truncate_matiere_label(self, label_matiere, max_lines: int, max_width: int):
        if int(self.get_string_width(label_matiere)) <= (max_width * max_lines) - 3:
            return label_matiere
        labels = label_matiere.split()
        matiere_label = ""
        i = 0
        j = 1
        while i < len(labels) and j <= max_lines:
            label = labels[i]
            if label in ('du', 'de', 'le', 'la', 'et'):
                if i + 1 < len(labels):
                    label += f" {labels[i + 1]}"
                    i += 1
            matiere_label += truncate_str(self, label, max_with=max_width-3)
            i += 1
            if j < max_lines:
                matiere_label += "\n"
            j += 1
        return matiere_label

    def truncate_name(self, text, col_width, max_lines=2, ellipsis="…"):
        avail = col_width - 2 * self.c_margin - 0.5  # 0,5 mm de marge de sécurité
        lines, current = [], ""
        for word in text.split():
            test = f"{current} {word}".strip()
            if self.get_string_width(test) <= avail:
                current = test
            else:
                if current:
                    lines.append(current)
                current = word
        if current:
            lines.append(current)

        if len(lines) <= max_lines:
            return text

        last = lines[max_lines - 1]
        while last and self.get_string_width(last + ellipsis) > avail:
            last = last[:-1]
        return " ".join(lines[:max_lines - 1] + [last.rstrip() + ellipsis])

    def marks_table(self):
        self.ln()
        n = len(self.data['matieres_data'])
        if n > 21:
            n = 21
        largeur = ((((((12, 11)[n == 10], 10)[n == 11], 9)[14 > n >= 12], 8)[n >= 14], 7)[n >= 16], 6)[n >= 18]
        w = 285 - 7 - (n * largeur * 2)
        col_widths = [7, w]
        header = list()
        for matiere in self.data['matieres_data'][:21]:
            header.append(self.truncate_matiere_label(
                matiere['label'], max_lines=self.data['max_words'] if self.data['max_words'] < 3 else 2,
                max_width=(largeur*2)-3)
            )
            col_widths.append(largeur)
            col_widths.append(largeur)
        table = Table(self, line_height=4, col_widths=col_widths, text_align="CENTER", markdown=True,
                      repeat_headings=TableHeadingsDisplay.ON_TOP_OF_EVERY_PAGE, num_heading_rows=2, width=285)
        th = table.row()
        self.set_fill_color(*GREY)
        th.cell("**N°**", rowspan=2)
        th.cell("**Nom(s) et Prénom(s)**", rowspan=2)
        for head in header:
            th.cell(f"**{head}**", colspan=2)

        th1 = table.row()

        for _ in header:
            th1.cell(f"**{self.data['evalx'][0]}**")
            th1.cell(f"**{self.data['evalx'][1]}**")

        self.set_fill_color(0)
        students = self.data['students_data']
        for i, student in enumerate(students):
            row = table.row()
            row.cell(f"{i + 1}")
            nom = student['nom']
            padding = 0
            print(int(self.get_string_width(nom + ".")) >= (w - 3) * 2, int(self.get_string_width(nom + ".")), w)
            if int(self.get_string_width(nom)) <= w - 3:
                padding = (2, 0)
            elif int(self.get_string_width(nom + ".")) >= (w - 3) * 2:
                nom = self.truncate_name(nom, w)
            row.cell(nom, align='L', padding=padding)
            student_notes = student['matieres_data']
            for matiere in self.data['matieres_data'][:21]:
                note1 = "/" if not student_notes.get(matiere['id']) \
                    else student_notes[matiere['id']].get('note1', '/')
                note2 = "/" if not student_notes.get(matiere['id']) \
                    else student_notes[matiere['id']].get('note2', '/')
                row.cell(f"{note1}")
                row.cell(f"{note2}")
        table.render()

    def sequential_marks_table(self):
        self.ln()
        n = len(self.data['matieres_data'])
        if n > 21:
            n = 21
        largeur = 14
        if 14 <= n <= 16:
            largeur = 13
        if 16 < n <= 18:
            largeur = 12
        elif 18 < n <= 20:
            largeur = 11
        elif 20 < n <= 22:
            largeur = 10
        w = 285 - 7 - (n * largeur)
        col_widths = [7, w]
        header = list()
        for matiere in self.data['matieres_data'][:21]:
            header.append(self.truncate_matiere_label(
                matiere['label'], max_lines=self.data['max_words'] if self.data['max_words'] < 3 else 2,
                max_width=largeur-3)
            )
            col_widths.append(largeur)
        table = Table(self, line_height=4, col_widths=col_widths, text_align="CENTER", markdown=True,
                      repeat_headings=TableHeadingsDisplay.ON_TOP_OF_EVERY_PAGE)
        th = table.row()
        self.set_fill_color(*GREY)
        th.cell("**N°**")
        th.cell("**Nom(s) et Prénom(s)**")
        for head in header:
            th.cell(f"**{head}**")

        self.set_fill_color(0)
        students = self.data['students_data']
        for i, student in enumerate(students):
            row = table.row()
            row.cell(f"{i + 1}")
            nom = student['nom']
            padding = 0
            if int(self.get_string_width(nom)) <= w - 3:
                padding = (2, 0)
            elif int(self.get_string_width(nom + ".")) >= (w - 3) * 2:
                nom = self.truncate_name(nom, w)
            row.cell(nom, align='L', padding=padding)
            student_notes = student['matieres_data']
            for matiere in self.data['matieres_data'][:21]:
                note = "/" if not student_notes.get(matiere['id']) \
                    else student_notes[matiere['id']].get('note1', '/')
                row.cell(f"{note}")
        table.render()

    def footer(self):
        self.set_y(-6)
        self.set_draw_color(230, 235, 240)
        self.set_text_color(*GREY_FOOTER)
        self.set_line_width(0.2)
        self.line(6, 204, 291, 204)
        self.set_font('inter', 'I', 7)
        self.cell(142.5, 6, "Document généré par Oméga School Manager", align='L')
        self.cell(142.5, 6, f"RELEVÉ DE NOTES {self.data['trimestre'].title()} • {self.data['label']} • Page "
                             f"{self.page_no()}/{{nb}}", align='R')


TITLES = {'m': "Mr", 'mme': "Ms"}
class ReportCard(FPDF):

    def __init__(self, *args, **kwargs):
        super().__init__()
        add_fonts(self)
        self.set_margins(6, 6, 6)
        self.set_auto_page_break(auto=True, margin=6)
        self.set_font('inter', '', 8)
        self.bold = FontFace(emphasis='B')
        data = kwargs.pop('data')
        self.set_title(data['filename'].removesuffix(".pdf"))
        school_data = data['school_data']
        school_data['logo'] = resize_image(school_data['logo'], new_width=308)
        self.default_student_photo = resize_image("static/image/student.jpg", id_card=True, ratio=(26, 30))
        self.trimestre, annee = data.pop('trimestre'), data.pop('annee')
        moy_gen = data['moyenne_generale']
        min_max = data['min-max']
        nb = data['nb']
        nb_admis = data['nb_admis']
        taux = data['taux_reussite']
        classroom_data = data['classroom_data']
        self.fr = "FR" in classroom_data['subsystem']
        matieres_data = data['matieres_data']
        total_coef = classroom_data['total_coef']
        with_competences = data['with_competences']
        self.seuil = data['seuil']
        self.nb_pages = 1
        self.nb_matieres = len(matieres_data)
        for i in range(len(data['students_data'])):
            self.i = i
            if i == 0:
                if self.trimestre != "ANNUEL" and with_competences:
                    """
                    PDF jetable : on dessine le 1er bulletin uniquement pour MESURER combien de pages il occupe. page_no()
                    donne ce nombre directement -> ni output(), ni pypdf (plus rapide, et une dépendance de moins dans ce chemin)."""
                    pdf = FPDF()
                    add_fonts(pdf)
                    pdf.set_margins(6, 6, 6)
                    pdf.set_auto_page_break(True, margin=6)
                    pdf.set_font('inter', '', 8)
                    self.draw_student_reportcard(pdf, data, 0, school_data, self.trimestre, annee, classroom_data,
                                                 matieres_data, total_coef, min_max, moy_gen, taux, nb, nb_admis,
                                                 chef=school_data['chef'])
                    self.nb_pages = pdf.page_no()
            # TODO
            if self.nb_pages > 1:
                self.nom = data['students_data'][0]['student']['short_name'] if i ==0 else\
                    data['students_data'][i-1]['student']['short_name']
            self.draw_student_reportcard(self, data, i, school_data, self.trimestre, annee, classroom_data,
                                         matieres_data, total_coef if data['students_data'][i]['total_coeff'] == "/" else data['students_data'][i]['total_coeff'], min_max, moy_gen, taux, nb, nb_admis,
                                         chef=school_data['chef'])
            if self.nb_pages > 1:
                self.nom = data['students_data'][i]['student']['short_name']

    #TODO
    def footer(self):
        self.set_y(-6)
        self.set_draw_color(230, 235, 240)
        self.set_text_color(*GREY_FOOTER)
        self.set_line_width(0.2)
        self.line(6, 291, 204, 291)
        self.set_font('inter', 'I', 7)
        self.cell(100, 6, f"{'Document généré par' if self.fr else 'Generated by'} Oméga School Manager", align='L')
        if self.nb_pages > 1:
            page = (self.nb_pages, self.page_no() % self.nb_pages)[self.page_no() % self.nb_pages != 0]
            if page != 1:
                self.cell(98, 6, f"{'BULLETIN' if self.fr else 'REPORT CARD'} {self.trimestre.title()} • {self.nom} • Page {page}/{self.nb_pages}",
                          align='R')
            else:
                self.cell(98, 6, f"{'BULLETIN' if self.fr else 'REPORT CARD'} {self.trimestre.title()} • Page {page}/{self.nb_pages}", align='R')
        else:
            self.cell(98, 6, f"{'BULLETIN' if self.fr else 'REPORT CARD'} {self.trimestre.title()}", align='R')

    def draw_student_reportcard(self, pdf, data, i, school_data, trimestre, annee, classroom_data, matieres_data,
                                total_coef, min_max, moy_gen, taux, nb, nb_admis, chef):
        pdf.add_page()
        pdf.set_y(6)
        self.school_infos(pdf, school_data=school_data)
        
        self.infos(pdf, trimestre, annee)
        pdf.ln()
        self.student_infos(pdf, student_data=data['students_data'][i]['student'], classroom_data=classroom_data)
        total_notes = data['students_data'][i]['total_notes']
        moyenne = data['students_data'][i]["moyenne"]
        pdf.ln(2)
        if self.trimestre == 'ANNUEL':
            moyennes = (
                data['students_data'][i]["moyenne1"] if data['students_data'][i]["moyenne1"] else "/",
                data['students_data'][i]["moyenne2"] if data['students_data'][i]["moyenne2"] else "/",
                data['students_data'][i]["moyenne3"] if data['students_data'][i]["moyenne3"] else "/"
            )
            rangs = (
                data['students_data'][i]["rang1"],
                data['students_data'][i]["rang2"],
                data['students_data'][i]["rang3"]
            )
            self.annual_student_notes(pdf, matieres_data=matieres_data, total_coef=total_coef, total_notes=total_notes,
                                      student_notes=data['students_data'][i]['matieres_data'], moyenne=moyenne,
                                      groupes=data['groupes'], moyennes=moyennes, rangs=rangs)
        else:
            if data['with_competences']:
                self.student_notes(pdf, matieres_data=matieres_data, total_coef=total_coef, total_notes=total_notes,
                                   student_notes=data['students_data'][i]['matieres_data'], moyenne=moyenne)
            else:
                self.student_notes_without_competences(pdf, matieres_data=matieres_data, total_coef=total_coef,
                                                       total_notes=total_notes,
                                                       student_notes=data['students_data'][i]['matieres_data'],
                                                       moyenne=moyenne, groupes=data['groupes'])
        rang = data['students_data'][i]['rang']
        appr = data['students_data'][i]['appr']
        appreciation = data['students_data'][i]['appreciation']
        cote = data['students_data'][i]['cote']
        pdf.ln(4)
        self.discipline(pdf, discipline=data['students_data'][i]['discipline'], total_notes=total_notes, appr=appr,
                        total_coef=total_coef, moyenne=moyenne, rang=rang, cote=cote, moy_gen=moy_gen, taux=taux,
                        min_max=min_max, nb=nb, nb_admis=nb_admis, appreciation=appreciation, chef=chef)

    def school_infos(self, pdf, school_data):
        widths = (75.25, 47.5, 75.25)
        table = Table(pdf, line_height=3, col_widths=widths, text_align="CENTER", first_row_as_headings=False,
                      borders_layout="NONE", markdown=True)
        row = table.row()
        row.cell("**RÉPUBLIQUE DU CAMEROUN**")
        row.cell("", rowspan=9)
        row.cell("**REPUBLIC OF CAMEROON**")

        row = table.row()
        pdf.set_font_size(7)
        row.cell("__**Paix - Travail - Patrie**__")
        row.cell("__**Peace - Work - Fatherland**__")
        pdf.set_font_size(8)

        row = table.row()
        row.cell("**********", style=self.bold)
        row.cell("**********", style=self.bold)

        row = table.row()
        row.cell("MINISTÈRE DES ENSEIGNEMENTS SECONDAIRES")
        row.cell("MINISTRY OF SECONDARY EDUCATION")

        row = table.row()
        row.cell("**********", style=self.bold)
        row.cell("**********", style=self.bold)

        row = table.row()
        row.cell(f"{school_data['region']}")
        row.cell(f"{school_data['rgn']}")

        row = table.row()
        row.cell("**********", style=self.bold)
        row.cell("**********", style=self.bold)

        row = table.row()
        row.cell(f"{school_data['departement']}")
        row.cell(f"{school_data['dptm']}")

        row = table.row()
        row.cell("**********", style=self.bold)
        row.cell("**********", style=self.bold)

        row = table.row()
        row.cell(f"**{school_data['nom']}**", v_align=VAlign.T)
        pdf.set_font_size(7)
        row.cell(f"**{school_data['immatriculation'] or f'B.P. {school_data['pobox']}'}**\n__Tél : {school_data['contact']}__")
        pdf.set_font_size(8)
        row.cell(f"**{school_data['name']}**", v_align=VAlign.T)

        pdf.image(school_data['logo'], x=92, y=6, w=26, keep_aspect_ratio=True)
        table.render()

    def infos(self, pdf, trimestre, annee):
        pdf.set_font("inter", 'B', 12)
        pdf.set_text_color(10, 61, 98)
        pdf.cell(0, 7, f"{f'BULLETIN SCOLAIRE {trimestre}' if self.fr else f'{trimestre} REPORT CARD'}", align='C')
        pdf.set_text_color(0)
        pdf.ln()
        pdf.set_font("inter", '', 8)
        pdf.cell(0, 2, f"__**{'Année scolaire' if self.fr else 'School Year'} : {annee}**__", align='C', markdown=True)
        pdf.ln()

    def student_infos(self, pdf, student_data, classroom_data):
        widths = (29, 70, 39, 20, 40)
        table = Table(pdf, line_height=4, col_widths=widths, text_align="LEFT", first_row_as_headings=False,
                      markdown=True)
        row = table.row()
        photo = resize_image(student_data['photo'], id_card=True, ratio=(26, 30)) if student_data[
            'photo'] else self.default_student_photo
        row.cell(img=photo, padding=1, rowspan=4, border=CellBordersLayout.NONE)
        row.cell(f"{'Nom(s) et Prénom(s) de l''élève' if self.fr else 'Name of Student'} : **{student_data['nom']}**", colspan=3)
        row.cell(f"{'Classe' if self.fr else 'Class'} : **{classroom_data['label']}**")

        row = table.row()
        row.cell(f"{'Date et lieu de naissance' if self.fr else 'Date and place of birth'} : {student_data['date_lieu_naissance']}",colspan=2)
        row.cell(f"{'Sexe' if self.fr else 'Gender'} : {student_data['sexe']}")
        row.cell(f"{'Effectif' if self.fr else 'Class enrollment'} : {classroom_data['effectif']}")

        row = table.row()
        row.cell(f"{'Matricule' if self.fr else 'Unique Identification number'} : " + (f"**{student_data['matricule']}**" if student_data['matricule'] else ''))
        row.cell(f"{'Redoublant(e)' if self.fr else 'Repeater'} : ",
                 align="RIGHT", border=CellBordersLayout.TOP | CellBordersLayout.BOTTOM | CellBordersLayout.LEFT)
        self.draw_tic_orx(row, student_data['statut'], align="L",
                          border=CellBordersLayout.TOP | CellBordersLayout.BOTTOM | CellBordersLayout.RIGHT)
        row.cell(f"{'Professeur principal' if self.fr else 'Class master'} : {self.enseignant(classroom_data['titulaire'].__str__())}", rowspan=2)

        row = table.row()
        row.cell(f"{'Nom(s) et contact(s) de Parents / Tuteurs' if self.fr else 'Parent''s/Guardian''s name and contact'} :\n{student_data['pere']}\n{student_data['mere']}\n",
                 colspan=3, v_align=VAlign.T)
        table.render()

    def enseignant(self, enseignant: str) -> str:
        if not self.fr:
            return re.sub(r"^(mme|m)\.?\s+", lambda m: TITLES[m.group(1).lower()] + " ", enseignant, flags=re.IGNORECASE)
        return enseignant

    def student_notes(self, pdf, matieres_data, total_coef, total_notes, student_notes, moyenne):
        if self.fr:
            header = ["MATIÈRE ET\nNOM DE L'ENSEIGNANT", "COMPÉTENCES ÉVALUÉES", "N/20", "M/20", "Coef", "M x Coef",
                      "Côte", "[Min - Max]", "Appréciation et Visa de l'enseignant"]
        else:
            header = ["Subject and\nTeacher's Names", "COMPETENCIES EVALUATED", "MK/20", "AV/20", "Coef", "AV x Coef",
                      "GRADE", "[Min - Max]", "Remarks and teacher's signature"]
        widths = [34.2, 62, 11.7, 13.2, 9.8, 15.7, 9.8, 15.6, 28]
        table = Table(pdf, line_height=4, col_widths=widths, text_align="CENTER", markdown=True,
                      repeat_headings=TableHeadingsDisplay.NONE)
        th = table.row()
        self.set_fill_color(*GREY)
        for head in header:
            th.cell(f"**{head}**")
        self.set_fill_color(0)
        for matiere_data in matieres_data:
            tr1 = table.row()
            tr1.cell(f"**{matiere_data['label']}**\n{self.enseignant(matiere_data['enseignant'])}", align="LEFT", rowspan=2)
            if not matiere_data['compt2']:
                tr1.cell(f"{matiere_data['compt1']}", rowspan=2, align="LEFT")
            else:
                tr1.cell(f"{matiere_data['compt1']}", align="LEFT")
            note1 = "/" if not student_notes.get(matiere_data['id'])\
                else student_notes[matiere_data['id']].get('note1', '/')
            self.colored_cell(tr1, note1)
            moy = "/" if not student_notes.get(matiere_data['id']) \
                else student_notes[matiere_data['id']].get('moy', '/')
            self.colored_cell(tr1, moy, rowspan=2)
            tr1.cell(f"{matiere_data['coef']}", rowspan=2)
            moy_coef = "/" if not student_notes.get(matiere_data['id']) \
                else student_notes[matiere_data['id']].get('moy*coef', '/')
            tr1.cell(f"{moy_coef}", rowspan=2)
            cote = "/" if not student_notes.get(matiere_data['id']) \
                else student_notes[matiere_data['id']].get('cote', '/')
            tr1.cell(f"{cote}", rowspan=2)
            tr1.cell(f"{matiere_data['min-max']}", rowspan=2)
            appr = "/" if not student_notes.get(matiere_data['id']) \
                else student_notes[matiere_data['id']].get('appr', '/')
            tr1.cell(f"{appr}", rowspan=2, align="LEFT")

            tr2 = table.row()
            if matiere_data['compt2']:
                tr2.cell(f"{matiere_data['compt2']}", align="LEFT")
            note2 = "/" if not student_notes.get(matiere_data['id']) \
                else student_notes[matiere_data['id']].get('note2', '/')
            self.colored_cell(tr2, note2)
        trn = table.row()
        self.set_fill_color(*GREY)
        trn.cell("**TOTAL**", colspan=4, align='R', padding=(0.5, 0))
        trn.cell(f"**{total_coef}**")
        trn.cell(f"**{total_notes}**")
        trn.cell(f"**{'MOYENNE' if self.fr else 'STUDENT AVERAGE'} : {moyenne if moyenne else '/'}**", align="L", colspan=3)
        self.set_fill_color(0)
        table.render()

    def annual_student_notes(self, pdf, matieres_data, total_coef, total_notes, student_notes, moyenne, groupes,
                             moyennes, rangs):
        if self.fr:
            header = ["MATIÈRE", "NOM DE L'ENSEIGNANT", "TRIM 1", "TRIM 2", "TRIM 3", "MOY", "Coef", "MOY x Coef",
                      "Côte", "[Min - Max]", "Appr"]
        else:
            header = ["Subject", "Teacher's Names", "1\u02e2\u1d57 TERM", "2\u207f\u1d48 TERM", "3\u02b3\u1d48 TERM",
                      "AV", "Coef", "AV x Coef", "GRADE", "[Min - Max]", "Rem."]
        widths = [35, 35, 13.5, 13.5, 13.5, 13.5, 10, 16, 10, 26, 12]
        table = Table(pdf, line_height=5, col_widths=widths, text_align="CENTER", markdown=True,
                      repeat_headings=TableHeadingsDisplay.NONE)
        th = table.row()
        self.set_fill_color(*GREY)
        for head in header:
            th.cell(f"**{head}**")
        self.set_fill_color(0)
        i = 0
        matiere_data = matieres_data[0]
        for groupe in groupes:
            total_notesg = 0
            total_coefg = 0
            while matiere_data['groupe'] == groupe:
                tr = table.row()
                label = truncate_str(pdf, matiere_data['label'], 31)
                tr.cell(f"**{label}**", align="LEFT")
                enseignant = truncate_str(self, self.enseignant(matiere_data['enseignant']), 31)
                tr.cell(f"{enseignant}", align="LEFT")
                moy1 = "/" if not student_notes.get(matiere_data['id']) \
                    else student_notes[matiere_data['id']].get('moy1', '/')
                self.colored_cell(tr, moy1)
                moy2 = "/" if not student_notes.get(matiere_data['id']) \
                    else student_notes[matiere_data['id']].get('moy2', '/')
                self.colored_cell(tr, moy2)
                moy3 = "/" if not student_notes.get(matiere_data['id']) \
                    else student_notes[matiere_data['id']].get('moy3', '/')
                self.colored_cell(tr, moy3)
                moy = "/" if not student_notes.get(matiere_data['id']) \
                    else student_notes[matiere_data['id']].get('moy', '/')
                self.colored_cell(tr, moy)
                tr.cell(f"{matiere_data['coef']}")
                moy_coef = "/" if not student_notes.get(matiere_data['id']) \
                    else student_notes[matiere_data['id']].get('moy*coef', '/')
                tr.cell(f"{moy_coef}")
                cote = "/" if not student_notes.get(matiere_data['id']) \
                    else student_notes[matiere_data['id']].get('cote', '/')
                tr.cell(f"{cote}")
                tr.cell(f"{matiere_data['min-max']}")
                appr = "/" if not student_notes.get(matiere_data['id']) \
                    else student_notes[matiere_data['id']].get('appr', '/')
                tr.cell(f"{appr}", align="LEFT")
                if moy_coef != "/":
                    total_notesg += moy_coef
                total_coefg += matiere_data['coef']
                if matiere_data != matieres_data[-1]:
                    i += 1
                    matiere_data = matieres_data[i]
                else:
                    break
            moyenneg = formated_float(total_notesg / total_coefg) if total_coefg else 0
            trg = table.row()
            self.set_fill_color(*GREY1)
            trg.cell(f"**{groupe}**", colspan=6, align='R')
            trg.cell(f"**{total_coefg}**")
            trg.cell(f"**{formated_float(total_notesg)}**")
            trg.cell(f"**{'MOYENNE' if self.fr else 'AVERAGE'} : {moyenneg if moyenneg else '/'}**", align="L", colspan=3)
            self.set_fill_color(0)
        trn = table.row()
        self.set_fill_color(*GREY)
        trn.cell(f"**{'Trim.' if self.fr else 'Term'} 1 : {moyennes[0]}; {rangs[0]} | {'Trim.' if self.fr else 'Term'} 2 : {moyennes[1]}; {rangs[1]} | {'Trim.' if self.fr else 'Term'} 3 : {moyennes[2]}; "
                 f"{rangs[2]}**", colspan=5, align='L', padding=(0.5, 0))
        trn.cell("**TOTAL**", align='R')
        trn.cell(f"**{total_coef}**")
        trn.cell(f"**{total_notes}**")
        trn.cell(f"**{'MOYENNE' if self.fr else 'AVERAGE'} : {moyenne if moyenne else '/'}**", align="L", colspan=3)
        self.set_fill_color(0)
        table.render()

    def student_notes_without_competences(self, pdf, matieres_data, total_coef, total_notes, student_notes, moyenne,
                                          groupes):
        if self.fr:
            header = ["MATIÈRE", "NOM DE L'ENSEIGNANT", "ÉVAL 1", "ÉVAL 2", "MOY", "Coef", "MOY x Coef", "Côte",
                      "[Min - Max]", "Appr"]
        else:
            header = ["Subject", "Teacher's Names", "EVAL 1", "EVAL 2", "AV", "Coef", "AV x Coef", "GRADE",
                      "[Min - Max]", "Rem."]
        widths = [38, 38, 15, 15, 15, 11, 16, 11, 26, 13]
        table = Table(pdf, line_height=5, col_widths=widths, text_align="CENTER", markdown=True,
                      repeat_headings=TableHeadingsDisplay.NONE)
        th = table.row()
        self.set_fill_color(*GREY)
        for head in header:
            th.cell(f"**{head}**")
        self.set_fill_color(0)
        i = 0
        matiere_data = matieres_data[0]
        for groupe in groupes:
            total_notesg = 0
            total_coefg = 0
            while matiere_data['groupe'] == groupe:
                tr = table.row()
                label = truncate_str(self, matiere_data['label'], 34)
                tr.cell(f"**{label}**", align="LEFT")
                enseignant = truncate_str(self, self.enseignant(matiere_data['enseignant']), 34)
                tr.cell(f"{enseignant}", align="LEFT")
                note1 = "/" if not student_notes.get(matiere_data['id']) \
                    else student_notes[matiere_data['id']].get('note1', '/')
                self.colored_cell(tr, note1)
                note2 = "/" if not student_notes.get(matiere_data['id']) \
                    else student_notes[matiere_data['id']].get('note2', '/')
                self.colored_cell(tr, note2)
                moy = "/" if not student_notes.get(matiere_data['id']) \
                    else student_notes[matiere_data['id']].get('moy', '/')
                self.colored_cell(tr, moy)
                tr.cell(f"{matiere_data['coef']}")
                moy_coef = "/" if not student_notes.get(matiere_data['id']) \
                    else student_notes[matiere_data['id']].get('moy*coef', '/')
                tr.cell(f"{moy_coef}")
                cote = "/" if not student_notes.get(matiere_data['id']) \
                    else student_notes[matiere_data['id']].get('cote', '/')
                tr.cell(f"{cote}")
                tr.cell(f"{matiere_data['min-max']}")
                appr = "/" if not student_notes.get(matiere_data['id']) \
                    else student_notes[matiere_data['id']].get('appr', '/')
                tr.cell(f"{appr}", align="LEFT")
                if moy_coef != "/":
                    total_notesg += moy_coef
                total_coefg += matiere_data['coef']
                if matiere_data != matieres_data[-1]:
                    i += 1
                    matiere_data = matieres_data[i]
                else:
                    break
            moyenneg = formated_float(total_notesg / total_coefg) if total_coefg else 0
            trg = table.row()
            self.set_fill_color(*GREY1)
            trg.cell(f"**{groupe}**", colspan=5, align='R')
            trg.cell(f"**{total_coefg}**")
            trg.cell(f"**{formated_float(total_notesg) if total_notesg else '/'}**")
            trg.cell(f"**{'MOYENNE' if self.fr else 'AVERAGE'} : {moyenneg if moyenneg else '/'}**", align="L", colspan=3)
            self.set_fill_color(0)
        trn = table.row()
        self.set_fill_color(*GREY)

        trn.cell("**TOTAL**", colspan=5, align='R', padding=(0.5, 0))
        trn.cell(f"**{total_coef}**")
        trn.cell(f"**{total_notes}**")
        trn.cell(f"**{'MOYENNE' if self.fr else 'AVERAGE'} : {moyenne if moyenne else '/'}**", align="L", colspan=3)
        self.set_fill_color(0)
        table.render()

    def discipline(self, pdf, discipline, total_notes, appr, total_coef, moyenne, rang, cote, moy_gen, taux,
                         min_max, nb, nb_admis, appreciation, chef):
        if pdf.get_y() + 58.5 > 291:
            pdf.add_page()
        widths = (25, 9.9, 24.7, 9.9, 19.5, 21.2, 24.5, 15.4, 31.5, 15.4)
        table = Table(pdf, line_height=4.5, col_widths=widths, text_align="L", markdown=True,
                      repeat_headings=TableHeadingsDisplay.NONE)
        th = table.row()
        self.set_fill_color(*GREY)
        th.cell("**Discipline**", colspan=4, align='C')
        th.cell(f"**{'Travail de l''élève' if self.fr else 'Student performance'}**", colspan=4, align='C')
        th.cell(f"**{'Profil de la classe' if self.fr else 'Class Profile'}**", colspan=2, align='C')
        self.set_fill_color(0)

        tr = table.row()
        tr.cell(f"{'Abs.non J (h)' if self.fr else 'Unjustified Abs. (h)'}")
        tr.cell(f"**{discipline['absnj']}**", align='C')
        tr.cell(f"{'Avertissement'if self.fr else 'Conduct Warning'}")
        self.draw_tic_orx(tr, discipline['avert'])
        tr.cell("TOTAL")
        self.colored_cell(tr, total_notes, align='C', condition=moyenne < 10)
        tr.cell(f"**{'APPRÉCIATION' if self.fr else 'REMARK'}**", colspan=2, align='C')
        tr.cell(f"{'Moyenne générale'if self.fr else 'Class Average'}")
        self.colored_cell(tr, moy_gen, align='C')

        tr = table.row()
        tr.cell(f"{'Abs just.(h)' if self.fr else 'Justified Abs. (h)'}", rowspan=2)
        tr.cell(f"**{discipline['absj']}**", align='C', rowspan=2)
        tr.cell(f"{'Blâme de conduite' if self.fr else 'Reprimand'}", rowspan=2)
        self.draw_tic_orx(tr, discipline['blame'], rowspan=2)
        tr.cell("COEF")
        tr.cell(f"{total_coef}", align='C')
        tr.cell(f"{'CTBA' if self.fr else 'CVWA'}")
        self.draw_tic_orx(tr, appr == "CTBA")
        tr.cell("**[Min - Max]**", rowspan=2)
        tr.cell(f"**{min_max}**", align='C', rowspan=2)

        tr = table.row()
        tr.cell(f"MOYENNE {'ANNUELLE' if self.trimestre == 'ANNUEL' else 'TRIM'}" if self .fr else f"{'ANNUAL' if self.trimestre == 'ANNUAL' else 'TERM'} AVERAGE", rowspan=2)
        self.colored_cell(tr, moyenne if moyenne else "/", align='C', rowspan=2)
        tr.cell(f"{'CBA' if self.fr else 'CWA'}")
        self.draw_tic_orx(tr, appr == "CBA")

        tr = table.row()
        tr.cell(f"{'Retards (nb de fois)' if self.fr else 'Late (nbr of times)'}", rowspan=2)
        tr.cell(f"**{discipline['retards']}**", align='C', rowspan=2)
        tr.cell(f"{'Exclusions (jours)' if self.fr else 'Suspensions (days)'}", rowspan=2)
        tr.cell(f"**{discipline['excl']}**", align='C', rowspan=2)
        tr.cell("CA")
        self.draw_tic_orx(tr, appr == "CA")
        tr.cell(f"Nombre de moyennes >= {self.seuil}" if self.fr else "Number passed", rowspan=2)
        tr.cell(f"**{nb_admis}**", align='C', rowspan=2)

        tr = table.row()
        tr.cell(f"{'RANG' if self.fr else 'RANK'}")
        if rang == "/":
            tr.cell(f"**{rang}**", align='C')
        else:
            tr.cell(f"**{rang} / {nb}**", align='C')
        tr.cell(f"{'CMA' if self.fr else 'CAA'}")
        self.draw_tic_orx(tr, appr == "CMA")

        tr = table.row()
        tr.cell(f"{'Consignes (h)' if self.fr else 'Punishment (h)'}")
        tr.cell(f"**{discipline['consignes']}**", align='C')
        tr.cell(f"{'Exclusion déf' if self.fr else 'Expulsion'}")
        self.draw_tic_orx(tr, discipline['excl_def'])
        tr.cell("COTE" if self.fr else 'GRADE')
        tr.cell(f"{cote}", align='C')
        tr.cell("CNA")
        self.draw_tic_orx(tr, appr == "CNA")
        tr.cell("Taux de réussite" if self.fr else "Success rate")
        tr.cell(f"**{taux}**", align='C')

        tr = table.row()
        tr.cell(f"{'Appréciation du travail de l''élève (points forts et points à améliorer)' if self.fr else 'Remarks on student''s performance'} : "
                f"{f'**__{appreciation}__**' if self.nb_matieres < 19 else ''}", colspan=4, v_align=VAlign.T)
        tr.cell(f"Visa du Parent/\nTuteur{'\n\n\n\n\n' if self.nb_matieres < 19 else '\n\n\n'}" if self.fr else "Parent's/\nGuardian's signature\n\n\n\n\n", align='C', colspan=2, v_align=VAlign.T)
        tr.cell("Nom et visa du professeur principal" if self.fr else "Class master's signature", align='C', colspan=2, v_align=VAlign.T)
        tr.cell(f"Le {chef}", align='C', colspan=2, v_align=VAlign.T)

        table.render()

    def draw_tic_orx(self, tr, condition, align="C", **kwargs):
        current_font, current_style, current_size = self.font_family, self.font_style, 8
        self.set_font("ZapfDingbats", '', current_size)
        if condition:
            self.set_text_color(10, 61, 98)
            tr.cell(chr(52), align=align, **kwargs)
        else:
            self.set_text_color(210, 31, 60)
            tr.cell(chr(54), align=align, **kwargs)
        self.set_font(current_font, current_style, current_size)
        self.set_text_color(0)

    def colored_cell(self, tr, moy, **kwargs):
        condition = kwargs.pop('condition') if 'condition' in kwargs.keys() else False
        if moy != "/":
            if moy < 10 or condition:
                self.set_text_color(210, 31, 60)
            else:
                self.set_text_color(10, 61, 98)
        tr.cell(f"**{moy}**", **kwargs)
        self.set_text_color(0)
