# Create your models here.

from django.db import models
from django.db.models import Q
from authentification.models import User, TrancheHoraire
from staff.models import Personnel, Discipline, SubSystem
from django.db.models import When, Case, Value, IntegerField, F


class LVII(models.TextChoices):
    ALL = "Allemand", "Allemand"
    ESP = "Espagnol", "Espagnol"
    CHI = "Chinois", "Chinois"
    ARA = "Arabe", "Arabe"


class LVIII(models.TextChoices):
    RUS = "Russe", "Russe"
    ITA = "Italien", "Italien"


class ClassQuerySet(models.QuerySet):
    def order_by_niveau(self):
        order = {
            'Sixième'    : 1,
            'Cinquième'  : 2,
            'Quatrième'  : 3,
            'Troisième'  : 4,
            '1ère Année' : 5,
            '2ème Année' : 6,
            '3ème Année' : 7,
            '4ème Année' : 8,
            'Seconde'    : 9,
            'Première'   : 10,
            'Terminale'  : 11,
            'Form 1'   : 12,
            'Form 2'   : 13,
            'Form 3' : 14,
            'Form 4'  : 15,
            'Form 5'  : 16,
            'Lower 6': 17,
            'Upper 6': 18,
        }

        return self.order_by(
            Case(
                *[When(niveau=key, then=Value(value)) for key, value in order.items()],
                default=Value(999),
                output_field=IntegerField()
            )
        )


class Class(models.Model):
    id = models.IntegerField(primary_key=True)
    niveau = models.CharField(max_length=15)
    serie = models.CharField(max_length=10, blank=True, null=True)
    dfn = models.CharField(max_length=50, blank=True, null=True)
    disciplines = models.ManyToManyField(Discipline, blank=True, through="Matieres")
    subsystem = models.CharField(choices=SubSystem.choices, default=SubSystem.ESGFR, max_length=10)

    objects = ClassQuerySet.as_manager()

    class Meta:
        db_table = '"Class"'

    def __str__(self):
        name = self.niveau
        if self.serie:
            name += f" {self.serie}"
        return name


    @classmethod
    def add_matiere(cls, classe, discipline: Discipline, coeff: int):
        matiere = Matieres(sujet=discipline, classe=classe, coeff=coeff)
        from django.db.models import Max
        matiere.id = Matieres.objects.aggregate(max_id=Max('id'))['max_id'] + 1 or 1
        matiere.save()
        classrooms = ClassRoom.objects.prefetch_related('matieres').filter(classe=classe)
        for classroom in classrooms:
            ens = Enseignements(matiere=matiere, classroom=classroom, rapporteur=get_staff_member())
            ens.save()

    @classmethod
    def remove_matiere(cls, classe, discipline: Discipline):
        return classe.disciplines.remove(discipline)


def groups_order(serie, subsystem="ESG-FR"):
    if subsystem == 'ESG-FR':
        if serie in ['A1', 'A2', 'A3', 'A4', 'A5', 'ABI']:
            order = {
                'Langues et Littératures': 1,
                'Sciences Humaines': 2,
                'Sciences et Technologies': 3,
                'Arts et Cultures Nationales': 4,
                'Développement Personnel': 5,
            }
        elif serie in ['C', 'D', 'E', 'TI']:
            order = {
                'Sciences et Technologies': 1,
                'Langues et Littératures': 2,
                'Sciences Humaines': 3,
                'Arts et Cultures Nationales': 4,
                'Développement Personnel': 5,
            }
        elif serie == 'SH':
            order = {
                'Sciences Humaines': 1,
                'Langues et Littératures': 2,
                'Sciences et Technologies': 3,
                'Arts et Cultures Nationales': 4,
                'Développement Personnel': 5,
            }
        elif serie == 'AC':
            order = {
                'Arts du Cinéma': 1,
                'Langues et Littératures': 2,
                'Sciences Humaines': 3,
                'Sciences et Technologies': 4,
                'Arts et Cultures Nationales': 5,
                'Développement Personnel': 6,
            }
        elif serie in []:
            order = {
                'Arts du Cinéma': 1,
                'Langues et Littératures': 2,
                'Sciences Humaines': 3,
                'Sciences et Technologies': 4,
                'Arts et Cultures Nationales': 5,
                'Développement Personnel': 6,
            }
        else:
            order = {
                'Sciences et Technologies': 1,
                'Langues et Littératures': 2,
                'Sciences Humaines': 3,
                'Arts et Cultures Nationales': 4,
                'Développement Personnel': 5,
            }
    elif subsystem == 'EST-FR':
        order = {
            'Enseignement Général': 1,
            'Matières Professionnelles': 2,
            'Développement Personnel': 3,
        }
    elif subsystem == 'ESG-EN':
        if serie == "Arts":
            order = {
                'Languages and Literature': 1,
                'Social Sciences': 2,
                'Science and Technology': 3,
                'Personal Development': 4,
            }
        elif serie == "Sciences":
            order = {
                'Science and Technology': 1,
                'Social Sciences': 2,
                'Languages and Literature': 3,
                'Personal Development': 4,
            }
        else:
            order = {
                'Languages and Literature': 1,
                'Science and Technology': 2,
                'Social Sciences': 3,
                'Personal Development': 4,
            }
    else:
        order = {}
    return order


class MatieresQuerySet(models.QuerySet):
    def order_by_domain_and_coef(self, serie='', subsystem='ESG-FR'):
        order = groups_order(serie, subsystem)
        return self.order_by(
            Case(
                *[When(sujet__groupe=key, then=Value(value)) for key, value in order.items()],
                default=Value(999),
                output_field=IntegerField()
            ),
            '-coeff', 'sujet__label'
        )


class Matieres(models.Model):
    sujet = models.ForeignKey(Discipline, on_delete=models.CASCADE)
    classe = models.ForeignKey(Class, on_delete=models.CASCADE)
    coeff = models.IntegerField()

    objects = MatieresQuerySet.as_manager()

    class Meta:
        db_table = '"Matieres"'

    def __str__(self):
        return f"{self.sujet.label} en {self.classe}"

    @property
    def label_and_coeff(self):
        return f"{self.sujet.label}, coeff: {self.coeff}"

    @property
    def delete_message(self):
        return f"{self.sujet.label} retiré avec succès en classe de {self.classe}"


class ClassRoomQuerySet(models.QuerySet):
    def priorite_par_serie(self, serie, lv2, lv3):
        from collections import OrderedDict
        queryset = self.annotate(
            serie=Case(
                When(classe__serie=serie, lv2__isnull=False, lv2=lv2, lv3__isnull=False, lv3=lv3, then=Value(0)),
                When(lv2__isnull=False, lv2=lv2, lv3__isnull=False, lv3=lv3, then=Value(1)),
                When(Q(classe__serie=serie) & (Q(lv2__isnull=False, lv2=lv2) | Q(lv3__isnull=False, lv3=lv3)), then=Value(2)),
                When(Q(lv2__isnull=False, lv2=lv2) | Q(lv3__isnull=False, lv3=lv3), then=Value(3)),
                When(classe__serie=serie, then=Value(4)),
                default=Value(999),
                output_field=IntegerField()
            )
        ).order_by('serie')

        ids = list(queryset.values_list('id', flat=True))
        ids = list(OrderedDict.fromkeys((ids)))
        preserved = Case(
            *[When(pk=pk, then=pos) for pos, pk in enumerate(ids)],
            output_field=IntegerField()
        )
        return self.filter(pk__in=ids).order_by(preserved)

    def order_by_niveau(self):
        order = {
            'Sixième'    : 1,
            'Cinquième'  : 2,
            'Quatrième'  : 3,
            'Troisième'  : 4,
            '1ère Année' : 5,
            '2ème Année' : 6,
            '3ème Année' : 7,
            '4ème Année' : 8,
            'Seconde'    : 9,
            'Première'   : 10,
            'Terminale'  : 11,
            'Form 1'   : 12,
            'Form 2'   : 13,
            'Form 3' : 14,
            'Form 4'  : 15,
            'Form 5'  : 16,
            'Lower 6': 17,
            'Upper 6': 18,
        }

        return self.order_by(
            Case(
                *[When(classe__niveau=key, then=Value(value)) for key, value in order.items()],
                default=Value(999),
                output_field=IntegerField()
            ), 'classe__serie', 'code'
        )


class ClassRoom(models.Model):
    classe = models.ForeignKey(Class, on_delete=models.CASCADE)
    code = models.CharField(max_length=30)
    lv2 = models.CharField(choices=LVII.choices, null=True, max_length=15)
    lv3 = models.CharField(choices=LVIII.choices, null=True, max_length=15)
    matieres = models.ManyToManyField(Matieres, through="Enseignements")
    titulaire = models.ForeignKey(Personnel, on_delete=models.SET_NULL, null=True, related_name="titulaire")
    # Horodatage de la dernière modification des notes, PAR TRIMESTRE.
    # C'est LA clé de l'obsolescence : on compare cette date à celle de
    # l'archive pour savoir s'il faut régénérer, ou si l'archive est encore
    # à jour (donc réutilisable telle quelle).
    notes_updated_t1 = models.DateTimeField(null=True, blank=True)
    notes_updated_t2 = models.DateTimeField(null=True, blank=True)
    notes_updated_t3 = models.DateTimeField(null=True, blank=True)
    decisions_updated = models.DateTimeField(null=True, blank=True)

    # Moyenne minimale d'admission : 10 par défaut, mais chaque établissement
    # peut l'ajuster. Source UNIQUE pour bulletins, PV et statistiques.
    moyenne_min_admission = models.DecimalField(
        max_digits=4, decimal_places=2, default=10, help_text="Moyenne minimale d'admission (défaut : 10).")

    objects = ClassRoomQuerySet.as_manager()

    class Meta:
        db_table = '"ClassRoom"'

    def notes_updated_at(self, term_index):
        """term_index : 1, 2, 3 -> trimestre ; 0 -> annuel (le plus
        récent des trois, car le bulletin annuel dépend des trois)."""
        dates = [self.notes_updated_t1, self.notes_updated_t2, self.notes_updated_t3]
        if term_index in (1, 2, 3):
            return dates[term_index - 1]

        return max([d for d in dates if d], default=None)

    def classroom_defaulters(self, school_year, fee_type=None, on_installments=False):
        """Liste des élèves de la classe n'ayant pas soldé.
          fee_type=None        -> tous les frais confondus
          on_installments=True -> retard sur les tranches échues seulement
                                  (sinon : reste à payer global)
        Renvoie [(student, [lignes en défaut]), ...] trié par nom."""
        from student.models import StudentEnrollment

        result = []
        enrollments = (StudentEnrollment.objects.filter(school_year__libelle=school_year, classroom_id=self.pk).
                       select_related('student').order_by('student__nom', 'student__prenom'))
        for enr in enrollments:
            rows = enr.student.student_fee_status(school_year, classroom=self)
            if fee_type:
                rows = [r for r in rows if r["fee_type"].id == fee_type.id]
            key = "retard" if on_installments else "reste"
            bad = [r for r in rows if r[key] > 0]
            if bad:
                result.append((enr.student, bad))
        return result

    @property
    def active_students(self):
        """
        Élèves ACTIFS de la classe (exclut les désactivés).
        L'attribut brut self.students reste disponible si besoin de TOUT voir.
        """
        return self.students(manager="objects").all()

    @property
    def next_level(self):
        levels = ["Sixième", "Cinquième", "Quatrième", "Troisième", "Seconde", "Première", "Terminale"]
        index = levels.index(self.classe.niveau)
        if index == 6:
            return ""
        else:
            return levels[index + 1]

    @property
    def progression(self):
        return Personnel.enseignements_progression(None, self)

    @property
    def subjects(self):
        matieres = list()
        french, info = False, False
        for matiere in self.matieres.select_related('sujet').order_by_domain_and_coef(self.classe.serie):
            if (matiere.sujet.matiere != "Français" and matiere.sujet.matiere != "Informatique") or (
                    matiere.sujet.matiere == "Français" and not french) or (
                    matiere.sujet.matiere == "Informatique" and not info):
                matieres.append(matiere)
                if matiere.sujet.matiere == "Français":
                    french = True
                elif matiere.sujet.matiere == "Informatique":
                    info = True
        return matieres

    def enseignements(self):
        ens = list()
        french, info = False, False
        for elt in self.enseignement.select_related('matiere__sujet'):
            if (elt.matiere.sujet.matiere != "Français" and elt.matiere.sujet.matiere != "Informatique") or (
                    elt.matiere.sujet.matiere == "Français" and not french) or (
                    elt.matiere.sujet.matiere == "Informatique" and not info):
                ens.append(elt)
                if elt.matiere.sujet.matiere == "Français":
                    french = True
                elif elt.matiere.sujet.matiere == "Informatique":
                    info = True
        return ens

    def timetable_recap(self, mp):
        recap = list()
        total_heures = 0
        for matiere in self.subjects:
            if not mp:
                programmations = matiere.programmations.filter(classroom_id=self.id)
            else:
                programmations = Programmation.objects.filter(classrooms=self, matiere__sujet=matiere.sujet)
            if programmations.exists():
                label = matiere.sujet.label
                if matiere.sujet.matiere in ["Français", "Informatique"]:
                    label = matiere.sujet.matiere
                if label == "LVII":
                    label = self.lv2
                elif label == "LVIII":
                    label = self.lv3
                nb_heures = programmations.count()
                total_heures += nb_heures
                recap.append({
                    'matiere': label,
                    'color': self.subject_color(matiere),
                    'nb_heures': nb_heures
                })
        if total_heures:
            recap.append({
                'matiere': "Total",
                'color': "text-bg-dark",
                'nb_heures': total_heures
            })
        return recap if recap else None

    def subject_color(self, subject):
        subjects = [matiere.sujet for matiere in self.subjects]
        try:
            index = subjects.index(subject.sujet)
        except ValueError:
            index = 15
        if index == 0:
            return "bg-blue text-white"
        elif index == 1:
            return "text-bg-success"
        elif index == 2:
            return "text-bg-info"
        elif index == 3:
            return "text-bg-warning"
        elif index == 4:
            return "text-bg-danger"
        elif index == 5:
            return "text-bg-primary"
        elif index == 6:
            return "text-bg-dark"
        elif index == 7:
            return "bg-dark-pink text-white"
        elif index == 8:
            return "bg-green text-white"
        elif index == 9:
            return "bg-violet text-white"
        elif index == 10:
            return "bg-dark-blue text-white"
        elif index == 11:
            return "bg-dark-orange text-white"
        elif index == 12:
            return "text-bg-secondary"
        elif index == 13:
            return "bg-dark-cyan text-white"
        elif index == 14:
            return "bg-pink text-dark"
        elif index == 15:
            return "bg-yellow text-dark"
        return ""

    def __str__(self):
        langues = ""
        if self.lv2:
            langues += f", LVII: {self.lv2}"
        if self.lv3:
            langues += f", LVIII: {self.lv3}"
        return f"{self.code}: {self.classe.__str__()}{langues}"

    def classroom_to_dict(self):
        return {
            'label': self.code,
            'effectif': self.effectif,
            'titulaire': self.titulaire if self.titulaire else "",
            'total_coef': self.total_coef,
            'subsystem': self.classe.subsystem,
        }

    @classmethod
    def save_classroom(cls, classroom):
        classroom.save()
        classroom = (
            ClassRoom.objects.select_related('classe').prefetch_related('classe__disciplines').get(pk=classroom.pk)
        )
        classe = classroom.classe
        disciplines = classe.disciplines.all()
        sujet_ids = [discipline.id for discipline in disciplines]
        matieres = Matieres.objects.filter(sujet_id__in=sujet_ids, classe_id=classe.id)
        for matiere in matieres:
            Enseignements.objects.create(matiere=matiere, classroom=classroom, rapporteur=get_staff_member())

    @property
    def nb_filles(self):
        return self.students.filter(sexe="Fille").count()

    @property
    def nb_garcons(self):
        return self.students.filter(sexe="Garçon").count()

    @property
    def kind_numbers(self):
        g = self.students.filter(sexe="Garçon").count()
        f = self.students.filter(sexe="Fille").count()
        kind = ""
        if f > 0:
            kind += "Une Fille" if f == 1 else f"{f} Filles"
            if g > 0:
                kind += ", "
        if g > 0:
            kind += "Un Garçon" if g == 1 else f"{g} Garçons"
        return kind

    @property
    def level(self):
        langues = ""
        if self.lv2:
            langues += f", LVII: {self.lv2}"
        if self.lv3:
            langues += f", LVIII: {self.lv3}"
        return f"{self.classe.__str__()}{langues}"

    @property
    def total_coef(self):
        from django.db.models.aggregates import Sum
        return self.matieres.aggregate(Sum("coeff"))["coeff__sum"]

    @property
    def nb_matieres(self):
        return self.matieres.count()

    @property
    def effectif(self):
        return self.students.count()

    @property
    def class_teachers(self):
        values = []
        data = []
        data_has_titulaire = False
        enseignements = self.enseignement.order_by_domain_and_coef(self.classe.serie, subsystem=self.classe.subsystem)
        for enseignement in enseignements:
            if enseignement.enseignant:
                enseignant = enseignement.enseignant
                if enseignant not in values:
                    matiere = enseignement.matiere.sujet.matiere if enseignement.matiere.sujet.matiere in ["Français", "Informatique", "Histoire/Géographie"]\
                        else enseignement.matiere.sujet.label
                    if matiere == "LVII":
                        matiere = self.lv2
                    elif matiere == "LVIII":
                        matiere = self.lv3
                    staff_member = {
                        'nom': f"{enseignant.nom.split()[0]} {enseignant.prenom.split()[0]}" if enseignant.prenom else enseignant.nom,
                        'prenom': "",
                        'photo': enseignant.photo,
                        'sexe': "M" if enseignant.civilite == "Monsieur" else "F",
                        'matiere': matiere
                    }
                    if enseignant == self.titulaire:
                        data_has_titulaire = True
                        data.insert(0,staff_member)
                    else:
                        data.append(staff_member)
                values.append(enseignant)
        if not data_has_titulaire and self.titulaire is not None:
            titulaire = self.titulaire
            data.insert(0, {
                'nom': f"{titulaire.nom.split()[0]} {titulaire.prenom.split()[0]}" if titulaire.prenom else titulaire.nom,
                'prenom': "",
                'photo': titulaire.photo,
                'sexe': "M" if titulaire.civilite == "Monsieur" else "F",
                'matiere': None
            })
        return data

    @property
    def class_album_data(self):
        classroom_data = {
            'nom': self.code,
            'effectif': self.effectif,
            'filles': self.nb_filles,
            'garcons': self.nb_garcons,
            'has_titulaire': self.titulaire is not None
        }
        students_data = []
        for student in self.students.order_by('nom', 'prenom'):
            students_data.append({
                'nom': student.nom,
                'prenom': student.prenom,
                'photo': student.photo,
                'sexe': "M" if student.sexe == "Garçon" else "F",
            })
        data = {
            'classroom_data': classroom_data,
            'students_data': students_data,
            'teachers': self.class_teachers,
            'has_titulaire': self.titulaire is not None,
        }
        return data

    def update_seuil(self, seuil):
        from django.db import connection, transaction
        try:
            if seuil and self.moyenne_min_admission != seuil:
                self.moyenne_min_admission = seuil
                self.save(update_fields=["moyenne_min_admission"])

                # ▸ Préchauffage des bulletins en tâche de fond, déclenché seulement après que
                #   CETTE transaction soit validée (jamais avant, jamais si elle est annulée).
                from archives.tasks import maybe_prewarm_bulletin
                schema_name = connection.schema_name  # figé MAINTENANT
                pk, idx = self.pk, None  # évite toute ambiguïté de closure
                transaction.on_commit(
                    lambda: maybe_prewarm_bulletin.delay(schema_name, pk, idx))
        except Exception:
            pass

    def marks_report_data(self, evals, for_stats=False, pv=False, pv_ordered=False, for_global_stats=False, annual=False,
                          mentions=True, year=None, sequential=False):
        from note.models import Note
        from osm.utils import formated_float

        seuil = self.moyenne_min_admission
        notes = (
            Note.objects.select_related('enseignement__matiere__sujet', 'enseignement__enseignant').
            filter(eleve__classe_id=self.pk, eval__in=evals)
            .order_by_domain_and_coef(serie=self.classe.serie, subsystem=self.classe.subsystem)
        )
        students = list(self.students.all().order_by('nom', 'prenom'))
        students_data = [
            student.student_marks_report_data(evals=evals, notes=notes.filter(eleve_id=student.id),
                                              total_coef=self.total_coef, for_stats=for_stats, sequential=sequential,
                                              pv=pv, annual=annual, mentions=mentions, year=year) for student in students
        ]
        if not pv and not for_global_stats:
            classroom_matieres = self.matieres.order_by_domain_and_coef(serie=self.classe.serie, subsystem=self.classe.subsystem)
            if not for_stats:
                if classroom_matieres.count() > 15:
                    classroom_matieres = classroom_matieres
            matieres = list(classroom_matieres)
            matieres_data = list()
            max_words = 1
            for matiere in matieres:
                matiere_label = matiere.sujet.label
                if matiere_label == "LVII":
                    matiere_label = self.lv2
                elif matiere_label == "LVIII":
                    matiere_label = self.lv3
                data_matiere = {
                    'id': matiere.id,
                    'label': matiere_label
                }
                if for_stats:
                    nbfe, nbfr, nbge, nbgr, nbtr = 0, 0, 0, 0, 0
                    notes_moyennes = list()
                    for student_data in students_data:
                        matiere_data = student_data['matieres_data'].get(matiere.id)
                        if matiere_data:
                            note_moyenne = matiere_data['moy']
                            if note_moyenne != "/":
                                notes_moyennes.append(note_moyenne)
                                if student_data['sexe'] == 'F':
                                    nbfe += 1
                                    if note_moyenne >= seuil:
                                        nbfr += 1
                                        nbtr += 1
                                else:
                                    nbge += 1
                                    if note_moyenne >= seuil:
                                        nbgr += 1
                                        nbtr += 1
                    enseignant = notes.filter(enseignement__matiere_id=matiere.id, eval=evals[0])\
                        .first().enseignement.enseignant
                    data_matiere['enseignant'] = enseignant.short_name if enseignant else "/"
                    data_matiere['nbfe'], data_matiere['nbfr'], data_matiere['pcf'] = nbfe, nbfr,\
                        formated_float((nbfr / nbfe) * 100) if nbfe else 0
                    data_matiere['nbge'], data_matiere['nbgr'], data_matiere['pcg'] = nbge, nbgr,\
                        formated_float((nbgr / nbge) * 100) if nbge else 0
                    data_matiere['nbte'], data_matiere['nbtr'], data_matiere['pct'] = len(notes_moyennes), nbtr,\
                        formated_float((nbtr / len(notes_moyennes)) * 100) if notes_moyennes else 0
                    data_matiere['ppf'], data_matiere['ppg'], data_matiere['ppt'] = (
                        formated_float((data_matiere['nbfe'] / self.nb_filles) * 100) if self.nb_filles else 0,
                        formated_float((data_matiere['nbge'] / self.nb_garcons) * 100) if self.nb_garcons else 0,
                        formated_float((data_matiere['nbte'] / self.effectif) * 100 if self.effectif else 0)
                    )
                    data_matiere['min_max'] = f"[{min(notes_moyennes)} - {max(notes_moyennes)}]"
                    data_matiere['moyenne'] = formated_float(sum(notes_moyennes) / len(notes_moyennes)) if notes_moyennes else 0
                else:
                    nb_words = len(matiere_label.split())
                    for word in matiere_label.split():
                        if word in ('de', 'du', 'et', 'la', 'le'):
                            nb_words -= 1
                    if nb_words > max_words:
                        max_words = nb_words
                matieres_data.append(data_matiere)
        result = {
            'label': self.code,
            'effectif': self.effectif,
            'garcons': self.nb_garcons,
            'filles': self.nb_filles,
            'redoublants': self.students.filter(statut="Redoublant").count()
        }
        if for_stats or pv:
            moyenne_generale, taux, min_max, nb, nb_admis, result['nbfe'], result['nbfr'], result['nbge'],\
                result['nbgr'], result['pcf'], result['pcg'], result['min_std'], result['max_std'], result['min'],\
                result['max'] = self.set_rang(students_data, for_stats=True)
            result['ppf'], result['ppg'], result['ppt'], result['titulaire'] = (
                formated_float((result['nbfe'] / result['filles']) * 100) if result['filles'] else 0,
                formated_float((result['nbge'] / result['garcons']) * 100) if result['garcons'] else 0,
                formated_float((nb / result['effectif']) * 100) if result['effectif'] else 0,
                self.titulaire.short_name if self.titulaire else "/"
            )
            if pv:
                if pv_ordered:
                    students_data, moyenne_generale, taux, min_max, nb, nb_admis = self.set_rang(students_data,
                                                                                                 pv_orderd=True)
                else:
                    moyenne_generale, taux, min_max, nb, nb_admis = self.set_rang(students_data)
            result['moyenne_generale'], result['taux'], result['min_max'] = moyenne_generale, taux, min_max
            result['nbe'], result['nbr'] = nb, nb_admis
        if not for_stats:
            result['students_data'] = students_data
        if not pv and not for_global_stats:
            result['matieres_data'] = matieres_data
            if not for_stats:
                result['max_words'] = max_words
        result['seuil'] = self.moyenne_min_admission
        return result

    def set_rang(self, datas, cle_moyenne="moyenne", cle_rang="rang", for_stats=False, pv_orderd=False):
        from osm.utils import formated_float

        seuil = self.moyenne_min_admission
        ordered_data = sorted(datas, key=lambda x: x[cle_moyenne], reverse=True)
        if cle_moyenne == "moyenne":
            minim, maxim = float("inf"), float("-inf")
            if for_stats:
                min_std = max_std = ordered_data[0].get('nom')
            total_moyennes = 0
            nb = 0
            nb_admis = 0
        derniere_moyenne = None
        nb_ex_aequo = 0
        if for_stats:
            nbfe, nbfr, nbge, nbgr = 0, 0, 0, 0
        for i, data in enumerate(ordered_data):
            moy = data[cle_moyenne]
            if moy == 0:
                data[cle_rang] = "/"
                continue
            if moy != derniere_moyenne:
                rang = i + 1
                nb_ex_aequo = 1
                rang_str = f"{rang}ᵉ"
                derniere_moyenne = moy
            else:
                nb_ex_aequo += 1
                if nb_ex_aequo == 2:
                    ordered_data[i - 1][cle_rang] = ordered_data[i - 1][cle_rang] + " ex."
                rang_str = f"{rang}ᵉ ex."
            if rang == 1:
                sexe = data['sexe'] if 'sexe' in data else data['student']['sexe']
                rang_str = rang_str.replace("ᵉ", "ᵉʳ") if sexe == "M" else rang_str.replace("ᵉ", "ʳᵉ")
            data[cle_rang] = rang_str
            if cle_moyenne == "moyenne":
                total_moyennes += moy
                nb += 1
                if moy >= seuil:
                    nb_admis += 1
                if moy > maxim:
                    maxim = moy
                    if for_stats:
                        max_std = ordered_data[i].get('nom')
                if moy < minim:
                    minim = moy
                    if for_stats:
                        min_std = ordered_data[i].get('nom')
            if for_stats:
                if data.get('sexe') == 'F' or (data.get('student') and data.get('student').get('sexe')) == 'F':
                    nbfe += 1
                    if moy >= seuil:
                        nbfr += 1
                else:
                    nbge += 1
                    if moy >= seuil:
                        nbgr += 1
        if cle_moyenne == "moyenne":
            moyenne_generale = formated_float(total_moyennes / nb) if nb else 0
            taux = f"{formated_float((nb_admis / nb) * 100) if nb else 0}%"
            min_max = f"[{minim} - {maxim}]"
            if for_stats:
                return moyenne_generale, formated_float((nb_admis / nb) * 100) if nb else 0, min_max, nb, nb_admis,\
                    nbfe, nbfr, nbge, nbgr, formated_float((nbfr / nbfe) * 100) if nbfe else 0,\
                    formated_float((nbgr / nbge) * 100) if nbge else 0, min_std, max_std, minim, maxim
            if pv_orderd:
                return ordered_data, moyenne_generale, taux, min_max, nb, nb_admis
            return moyenne_generale, taux, min_max, nb, nb_admis

    def reportcard_data(self, evals, with_competences=True, for_livret=False, year=None, freeze=True):
        from note.models import Note

        notes = (
            Note.objects.select_related('enseignement__matiere__sujet', 'enseignement__enseignant').
            filter(eleve__classe_id=self.pk, eval__in=evals)
            .order_by_domain_and_coef(serie=self.classe.serie, subsystem=self.classe.subsystem)
        )
        students = list(self.students.all().order_by('nom', 'prenom'))
        lv2, lv3 = self.lv2 if not for_livret else None, self.lv3 if not for_livret else None
        students_data = [
            student.student_reportcard_data(evals=evals, total_coef=self.total_coef, lv2=lv2, lv3=lv3,
                                            notes=notes.filter(eleve_id=student.id),
                                            for_livret=for_livret) for student in students
        ]
        if for_livret:
            return students_data
        matieres = list(self.matieres.all().order_by_domain_and_coef(serie=self.classe.serie, subsystem=self.classe.subsystem))
        matieres_data = list()
        groupes = []

        for matiere in matieres:
            notes_moyennes = list()
            for student_data in students_data:
                matiere_data = student_data['matieres_data'].get(matiere.id)
                if matiere_data:
                    note_moyenne = matiere_data['moy']
                    if note_moyenne != "/":
                        notes_moyennes.append(note_moyenne)
            note = notes.filter(enseignement__matiere_id=matiere.id, eval=evals[0]).first()
            matiere_label = matiere.sujet.label
            if matiere_label == "LVII":
                matiere_label = lv2
            elif matiere_label == "LVIII":
                matiere_label = lv3
            data_matiere = {
                'id': matiere.id,
                'label': matiere_label,
                'enseignant': note.enseignement.enseignant.short_name if (note and note.enseignement.enseignant) else "/",
                'min-max': f"[{min(notes_moyennes)} - {max(notes_moyennes)}]",
                'coef': matiere.coeff,
            }
            if len(evals) == 2 and with_competences:
                note1 = notes.filter(enseignement__matiere_id=matiere.id, eval=evals[1]).first()
                data_matiere['compt1'] = note.competences
                data_matiere['compt2'] = note1.competences if note1.competences != note.competences else ""
            else:
                data_matiere['groupe'] = matiere.sujet.groupe
                if matiere.sujet.groupe not in groupes:
                    groupes.append(matiere.sujet.groupe)
            matieres_data.append(data_matiere)

        if len(evals) == 6:
            self.set_rang(students_data, "moyenne1", "rang1")
            self.set_rang(students_data, "moyenne2", "rang2")
            self.set_rang(students_data, "moyenne3", "rang3")
        moyenne_generale, taux, min_max, nb, nb_admis = self.set_rang(students_data)

        # ------------------------------------------------------------------
        #  Figer les résultats dans le parcours de l'élève
        #  Les valeurs sont celles qui viennent d'être calculées : on ne
        #  recalcule rien, on enregistre.
        # ------------------------------------------------------------------
        if freeze:
            freeze_enrollment_results(evals, students_data, year)

        return {
            'classroom_data': self.classroom_to_dict(),
            'matieres_data': matieres_data,
            'students_data': students_data,
            'moyenne_generale': moyenne_generale,
            'taux_reussite': taux,
            'nb': nb,
            'nb_admis': nb_admis,
            'min-max': min_max,
            'with_competences': with_competences,
            'groupes': groupes,
            'seuil': self.moyenne_min_admission
        }

    #  Le schéma courant est capturé AVANT on_commit(), dans une variable locale :
    #  on_commit() peut s'exécuter après que le thread ait déjà changé de contexte
    #  (requête suivante), donc lire connection.schema_name AU MOMENT du commit
    #  serait risqué. On le fige à l'appel.
    # -----------------------------------------------------------------------------
    def touch_notes(self, term_index=None, sequence=None):
        from django.db import connection, transaction
        from django.utils import timezone

        if term_index is None and sequence:
            term_index = (int(sequence) + 1) // 2
        if term_index not in (1, 2, 3):
            now = timezone.now()
            self.notes_updated_t1 = now
            self.notes_updated_t2 = now
            self.notes_updated_t3 = now
            fields = ["notes_updated_t1", "notes_updated_t2", "notes_updated_t3"]
        else:
            field = f"notes_updated_t{term_index}"
            fields = [field, ]
            setattr(self, field, timezone.now())
        self.save(update_fields=fields)

        # ▸ Préchauffage en tâche de fond, déclenché seulement après que CETTE transaction
        #   soit validée (jamais avant, jamais si elle est annulée).
        from archives.tasks import maybe_prewarm_bulletin
        schema_name = connection.schema_name          # figé MAINTENANT
        pk, idx = self.pk, term_index                  # évite toute ambiguïté de closure
        transaction.on_commit(
            lambda: maybe_prewarm_bulletin.delay(schema_name, pk, idx))


"""Écriture des résultats consolidés dans le parcours de l'élève."""
#: correspondance term_index -> (champ moyenne, champ rang)
_FIELDS = {
    (1, 2, 3, 4, 5, 6): ("moyenne_t1", "rang_t1", "moyenne_t2", "rang_t2", "moyenne_t3", "rang_t3",
                         "moyenne_annuelle", "rang_annuel", "discipline_t1", "discipline_t2",
                         "discipline_t3", "discipline"),
    (1, 2):             ("moyenne_t1", "rang_t1", "discipline_t1"),
    (3, 4):             ("moyenne_t2", "rang_t2", "discipline_t2"),
    (5, 6):             ("moyenne_t3", "rang_t3", "discipline_t3"),
}


def freeze_enrollment_results(evals, students_data, year):
    """Fige moyennes et rangs déjà calculés dans StudentEnrollment.

    evals               : le même paramètre passé à reportcard_data de ClassRoom
    students_data       : itérable de données d'élèves — AUCUN recalcul ici

    Coût : une lecture filtrée + un bulk_update limité aux lignes réellement
    modifiées. Sur une classe déjà figée, zéro écriture.
    """
    from student.models import StudentEnrollment, EnrollmentStatus
    from django.db import connection
    from authentification.models import School

    if evals != (1, 2, 3, 4, 5, 6):
        wanted = {student['student']['pk']: (student["moyenne"], student["rang"],
                                             student["discipline"]) for student in students_data}
    else:
        wanted = {student['student']['pk']: (student["moyenne1"], student["rang1"], student["moyenne2"], student["rang2"],
                                             student["moyenne3"], student["rang3"], student["moyenne"], student["rang"],
                                             student["discipline_t1"], student["discipline_t2"], student["discipline_t3"],
                                             student["discipline"]) for student in students_data}
    if not wanted:
        return 0

    fields = _FIELDS[evals]

    changed = []
    qs = (StudentEnrollment.objects
          .filter(school_year__libelle=year, student_id__in=wanted.keys())
          .only("id", "student_id", *fields))          # colonnes utiles
    for enr in qs:
        if evals != (1, 2, 3, 4, 5, 6):
            moy, rang, dst = wanted[enr.student_id]
            f_moy, f_rang, f_dst = fields
            if not enr.decided_by and dst['excl_def']:
                enr.decision = EnrollmentStatus.EXCLU
                enr.save(update_fields=["decision"])
            if getattr(enr, f_moy) != moy or getattr(enr, f_rang) != rang or getattr(enr, f_dst) != dst:
                setattr(enr, f_moy, moy)
                setattr(enr, f_rang, rang)
                setattr(enr, f_dst, dst)
                changed.append(enr)
        else:
            moy1, rang1, moy2, rang2, moy3, rang3, moy, rang, dst1, dst2, dst3, dst = wanted[enr.student_id]
            f_moy1, f_rang1, f_moy2, f_rang2, f_moy3, f_rang3, f_moy, f_rang, f_dst1, f_dst2, f_dst3, f_dst = fields
            if not enr.decided_by:
                if dst1['excl_def'] or dst2['excl_def'] or dst3['excl_def'] or dst['excl_def']:
                    enr.decision = EnrollmentStatus.EXCLU
                elif moy >= 10:
                    school = School.objects.filter(schema_name=connection.schema_name).first()
                    if ((school.type_ets in (School.Type.GSS, School.Type.GBSS, School.Type.GTSS) and enr.classroom.classe.niveau in ("Troisième", "4ème Année", "From Four"))
                        or (school.type_ets in (School.Type.GHS, School.Type.GBHS, School.Type.COL, School.Type.GTHS) and enr.classroom.classe.niveau in ("Terminale", "Upper Sixth"))):
                        enr.decision = EnrollmentStatus.SORTI
                    else:
                        enr.decision = EnrollmentStatus.PROMU
                else:
                    enr.decision = EnrollmentStatus.REDOUBLE
                enr.save(update_fields=["decision"])
            if (getattr(enr, f_moy1) != moy1 or getattr(enr, f_rang1) != rang1
                or getattr(enr, f_moy2) != moy2 or getattr(enr, f_rang2) != rang2
                or getattr(enr, f_moy3) != moy3 or getattr(enr, f_rang3) != rang3
                or getattr(enr, f_moy) != moy or getattr(enr, f_rang) != rang
                or getattr(enr, f_dst1) != dst1 or getattr(enr, f_dst2) != dst2
                or getattr(enr, f_dst3) != dst3 or getattr(enr, f_dst) != dst):
                setattr(enr, f_moy1, moy1); setattr(enr, f_rang1, rang1)
                setattr(enr, f_moy2, moy2); setattr(enr, f_rang2, rang2)
                setattr(enr, f_moy3, moy3); setattr(enr, f_rang3, rang3)
                setattr(enr, f_moy, moy); setattr(enr, f_rang, rang)
                setattr(enr, f_dst1, dst1); setattr(enr, f_dst2, dst2)
                setattr(enr, f_dst3, dst3); setattr(enr, f_dst, dst)
                changed.append(enr)

    if changed:
        StudentEnrollment.objects.bulk_update(changed, fields)
    return len(changed)


class EnseignementsQuerySet(models.QuerySet):
    def order_by_domain_and_coef(self, serie='', subsystem='ESG-FR'):
        order = groups_order(serie, subsystem)
        return self.order_by(
            Case(
                *[When(matiere__sujet__groupe=key, then=Value(value)) for key, value in order.items()],
                default=Value(999),
                output_field=IntegerField()
            ),
            '-matiere__coeff', 'matiere__sujet__label'
        )


class Enseignements(models.Model):
    matiere = models.ForeignKey(Matieres, on_delete=models.CASCADE)
    classroom = models.ForeignKey(ClassRoom, on_delete=models.CASCADE, related_name="enseignement")
    enseignant = models.ForeignKey(Personnel, on_delete=models.SET_NULL, null=True, related_name="enseignant")
    rapporteur = models.ForeignKey(Personnel, on_delete=models.SET_NULL, null=True, related_name="rapporteur")
    nlpt1 = models.IntegerField(blank=True, null=True)
    nlpp1 = models.IntegerField(blank=True, null=True)
    nlpt2 = models.IntegerField(blank=True, null=True)
    nlpp2 = models.IntegerField(blank=True, null=True)
    nlpt3 = models.IntegerField(blank=True, null=True)
    nlpp3 = models.IntegerField(blank=True, null=True)
    nlft1 = models.IntegerField(blank=True, null=True)
    nlfp1 = models.IntegerField(blank=True, null=True)
    nlft2 = models.IntegerField(blank=True, null=True)
    nlfp2 = models.IntegerField(blank=True, null=True)
    nlft3 = models.IntegerField(blank=True, null=True)
    nlfp3 = models.IntegerField(blank=True, null=True)

    objects = EnseignementsQuerySet.as_manager()

    def progression(self, classroom=None):
        from osm.utils import formated_float
        label = self.true_name_whithout_classroom if classroom else self.true_name
        nlpt1 = self.nlpt1 if self.nlpt1 else 0
        nlpt2 = self.nlpt2 if self.nlpt2 else 0
        nlpt3 = self.nlpt3 if self.nlpt3 else 0
        nlpt = nlpt1 + nlpt2 + nlpt3
        nlpp1 = self.nlpp1 if self.nlpp1 else 0
        nlpp2 = self.nlpp2 if self.nlpp2 else 0
        nlpp3 = self.nlpp3 if self.nlpp3 else 0
        nlpp = nlpp1 + nlpp2 + nlpp3
        nlft1 = self.nlft1 if self.nlft1 else 0
        nlft2 = self.nlft2 if self.nlft2 else 0
        nlft3 = self.nlft3 if self.nlft3 else 0
        nlft = nlft1 + nlft2 + nlft3
        nlfp1 = self.nlfp1 if self.nlfp1 else 0
        nlfp2 = self.nlfp2 if self.nlfp2 else 0
        nlfp3 = self.nlfp3 if self.nlfp3 else 0
        nlfp = nlfp1 + nlfp2 + nlfp3
        nlp1 = nlpt1 + nlpp1
        nlp2 = nlpt2 + nlpp2
        nlp3 = nlpt3 + nlpp3
        nlf1 = nlft1 + nlfp1
        nlf2 = nlft2 + nlfp2
        nlf3 = nlft3 + nlfp3
        nlp = nlpt + nlpp
        nlf = nlft + nlfp
        plt1 = formated_float((nlft1 / nlpt1) * 100) if nlpt1 else 0
        plt2 = formated_float((nlft2 / nlpt2) * 100) if nlpt2 else 0
        plt3 = formated_float((nlft3 / nlpt3) * 100) if nlpt3 else 0
        plt = formated_float((nlft / nlpt) * 100) if nlpt else 0
        plp1 = formated_float((nlfp1 / nlpp1) * 100) if nlpp1 else 0
        plp2 = formated_float((nlfp2 / nlpp2) * 100) if nlpp2 else 0
        plp3 = formated_float((nlfp3 / nlpp3) * 100) if nlpp3 else 0
        plp = formated_float((nlfp / nlpp) * 100) if nlpp else 0
        pl1 = formated_float((nlf1 / nlp1) * 100) if nlp1 else 0
        pl2 = formated_float((nlf2 / nlp2) * 100) if nlp2 else 0
        pl3 = formated_float((nlf3 / nlp3) * 100) if nlp3 else 0
        pl = formated_float((nlf / nlp) * 100) if nlp else 0
        result = {
            'label': label,
            'nlpt1': nlpt1 if nlpt1 else "/",
            'nlpt2': nlpt2 if nlpt2 else "/",
            'nlpt3': nlpt3 if nlpt3 else "/",
            'nlpt': nlpt if nlpt else "/",
            'nlpp1': nlpp1 if nlpp1 else "/",
            'nlpp2': nlpp2 if nlpp2 else "/",
            'nlpp3': nlpp3 if nlpp3 else "/",
            'nlpp': nlpp if nlpp else "/",
            'nlft1': nlft1 if nlft1 else "/",
            'nlft2': nlft2 if nlft2 else "/",
            'nlft3': nlft3 if nlft3 else "/",
            'nlft': nlft if nlft else "/",
            'nlfp1': nlfp1 if nlfp1 else "/",
            'nlfp2': nlfp2 if nlfp2 else "/",
            'nlfp3': nlfp3 if nlfp3 else "/",
            'nlfp': nlfp if nlfp else "/",
            'nlp1': nlp1 if nlp1 else "/",
            'nlp2': nlp2 if nlp2 else "/",
            'nlp3': nlp3 if nlp3 else "/",
            'nlf1': nlf1 if nlf1 else "/",
            'nlf2': nlf2 if nlf2 else "/",
            'nlf3': nlf3 if nlf3 else "/",
            'nlp': nlp if nlp else "/",
            'nlf': nlf if nlf else "/",
            'plt1': f"{plt1}%" if plt1 else "/",
            'plt2': f"{plt2}%" if plt2 else "/",
            'plt3': f"{plt3}%" if plt3 else "/",
            'plt': f"{plt}%" if plt else "/",
            'plp1': f"{plp1}%" if plp1 else "/",
            'plp2': f"{plp2}%" if plp2 else "/",
            'plp3': f"{plp3}%" if plp3 else "/",
            'plp': f"{plp}%" if plp else "/",
            'pl1': f"{pl1}%" if pl1 else "/",
            'pl2': f"{pl2}%" if pl2 else "/",
            'pl3': f"{pl3}%" if pl3 else "/",
            'pl': f"{pl}%" if pl else "/",
        }
        result['nlt1'] = f"{result['nlft1']} sur {result['nlpt1']}"
        result['nlt2'] = f"{result['nlft2']} sur {result['nlpt2']}"
        result['nlt3'] = f"{result['nlft3']} sur {result['nlpt3']}"
        result['nlt'] = f"{result['nlft']} sur {result['nlpt']}"
        result['nlpr1'] = f"{result['nlfp1']} sur {result['nlpp1']}"
        result['nlpr2'] = f"{result['nlfp2']} sur {result['nlpp2']}"
        result['nlpr3'] = f"{result['nlfp3']} sur {result['nlpp3']}"
        result['nlpr'] = f"{result['nlfp']} sur {result['nlpp']}"
        result['nl1'] = f"{result['nlf1']} sur {result['nlp1']}"
        result['nl2'] = f"{result['nlf2']} sur {result['nlp2']}"
        result['nl3'] = f"{result['nlf3']} sur {result['nlp3']}"
        result['nl'] = f"{result['nlf']} sur {result['nlp']}"
        if classroom:
            result['ens'] = self.enseignant.short_name if self.enseignant else None
        return result

    @property
    def true_name(self):
        label = self.matiere.sujet.label
        if self.matiere.sujet.matiere in ["Français", "Informatique"]:
            label = self.matiere.sujet.matiere
        if label == "LVII" and self.classroom.lv2:
            label = self.classroom.lv2
        if label == "LVIII" and self.classroom.lv3:
            label = self.classroom.lv3
        return f"{label} en {self.classroom.code}"

    @property
    def true_name_whithout_classroom(self):
        label = self.matiere.sujet.label
        if self.matiere.sujet.matiere in ["Français", "Informatique"]:
            label = self.matiere.sujet.matiere
        if label == "LVII" and self.classroom.lv2:
            label = self.classroom.lv2
        if label == "LVIII" and self.classroom.lv3:
            label = self.classroom.lv3
        return label

    def __str__(self):
        return self.matiere.__str__()

    class Meta:
        db_table = '"Enseignements"'

    @property
    def subject(self):
        return self.matiere.sujet.label


def get_staff_member():
    staff_members = Personnel.objects.select_related('user').order_by('id')
    for member_of_staff in staff_members:
        if member_of_staff.is_admin:
            return member_of_staff
    return None


class Programmation(models.Model):
    days = (
        (1, "Lundi"),
        (2, "Mardi"),
        (3, "Mercredi"),
        (4, "Jeudi"),
        (5, "Vendredi")
    )

    jour = models.IntegerField(choices=days)
    tranche_horaire = models.ForeignKey(TrancheHoraire, on_delete=models.CASCADE)
    matiere = models.ForeignKey(Matieres, on_delete=models.CASCADE, related_name="programmations")
    enseignant = models.ForeignKey(Personnel, null=True, on_delete=models.CASCADE, related_name="programmations")
    classroom = models.ForeignKey(ClassRoom, on_delete=models.CASCADE, related_name="programmations", null=True)
    classrooms = models.ManyToManyField(ClassRoom, related_name="mergedprogrammations")

    class Meta:
        db_table = '"Programmation"'
        constraints = [
            models.UniqueConstraint(fields=('jour', 'tranche_horaire', 'matiere', 'classroom'),
                                    name="unique_matiere_classroom_jour_tranche"),
            models.UniqueConstraint(fields=('jour', 'tranche_horaire', 'enseignant'),
                                    name="unique_enseignant_jour_tranche")
        ]

    @property
    def classes(self):
        if self.classroom:
            return self.classroom.code
        classrooms = ""
        classrooms_set = self.classrooms.order_by_niveau()
        for classroom in classrooms_set:
            classrooms += f"{classroom.code}"
            if classroom != classrooms_set.last():
                classrooms += ", "
        return classrooms

    @classmethod
    def create_mergedprogrammation(cls, jour, tranche_id, matiere_id, enseignant_id, classroom):
        programmation = Programmation.objects.filter(jour=jour, tranche_horaire_id=tranche_id,
                                                     enseignant_id=enseignant_id,
                                                     matiere__sujet=Matieres.objects.get(id=matiere_id).sujet)
        if programmation.exists():
            programmation.first().classrooms.add(classroom)
        else:
            programmation = Programmation.objects.create(jour=jour, tranche_horaire_id=tranche_id,
                                                         enseignant_id=enseignant_id, matiere_id=matiere_id)
            programmation.classrooms.add(classroom)

    @classmethod
    def update_mergedprogrammation(cls, programmation, jour, tranche_id, matiere_id, ex_id, enseignant_id, classroom):
        if (Matieres.objects.get(id=matiere_id).sujet !=
            Matieres.objects.get(id=programmation.matiere_id).sujet) or (ex_id != enseignant_id):
            programmation.classrooms.remove(classroom)
            if not programmation.classrooms.exists():
                programmation.delete()
            Programmation.create_mergedprogrammation(jour, tranche_id, matiere_id, enseignant_id, classroom)

    def short(self, classroom, recap=False):
        label = self.matiere.sujet.label
        if self.matiere.sujet.matiere in ["Français", "Informatique"]:
            label = self.matiere.sujet.matiere
        if label == "LVII":
            return classroom.lv2
        elif label == "LVII":
            return classroom.lv3
        if recap:
            return label
        if len(label) > 15:
            label = f"{label[:12]}..."
        return label

    def __str__(self):
        return f"{self.short}"
