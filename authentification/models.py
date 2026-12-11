from random import choices

from django.utils import timezone
from django_tenants.models import TenantMixin, DomainMixin
from django.db import models
from django.contrib.auth.models import AbstractUser
from datetime import time


class SchoolYear(models.Model):
    """
    Représente une année scolaire (ex: "2024/2025").

    Remplace l'ancienne fonction qui calculait l'année à la volée : une table
    permet de porter un ÉTAT (année courante, dates d'ouverture/clôture) et de
    servir de point d'ancrage pour les clés étrangères (enrollments, archives).
    """

    # Libellé d'affichage, généré automatiquement dans save() (ex: "2024/2025").
    libelle = models.CharField(max_length=9, unique=True, blank=True)

    # Année de début sous forme d'entier (ex: 2024).
    # Sert de clé de tri FIABLE (tri numérique), plus solide qu'un tri sur la
    # chaîne "2024/2025". C'est ce champ qu'on remplit ; le libellé en découle.
    annee_debut = models.IntegerField(unique=True)

    # Indique l'année en cours. Une SEULE année peut avoir is_current=True
    # (voir la contrainte partielle dans Meta plus bas).
    is_current = models.BooleanField(default=False)

    # Dates de cycle de vie de l'année (utiles pour l'archivage / la clôture).
    date_ouverture = models.DateField(null=True, blank=True)
    date_cloture = models.DateField(null=True, blank=True)

    class Meta:
        db_table = '"SchoolYear"'
        ordering = ['-annee_debut']  # la plus récente en premier
        verbose_name = "Année Scolaire"
        verbose_name_plural = "Années Scolaires"
        constraints = [
            # Garde-fou au niveau BASE DE DONNÉES : impossible d'avoir deux
            # années marquées "courantes" simultanément, même en cas de bug
            # applicatif. (Même pattern que ta contrainte partielle sur l'email
            # du Parent.)
            models.UniqueConstraint(
                fields=['is_current'],
                condition=models.Q(is_current=True),
                name='unique_current_school_year'
            )
        ]

    def __str__(self):
        return self.libelle

    def save(self, *args, **kwargs):
        # Génère le libellé automatiquement à partir de annee_debut
        # si on ne l'a pas fourni manuellement (ex: 2024 -> "2024/2025").
        if not self.libelle and self.annee_debut:
            self.libelle = f"{self.annee_debut}/{self.annee_debut + 1}"
        super().save(*args, **kwargs)

    @classmethod
    def current(cls):
        """Retourne l'année scolaire courante (ou None s'il n'y en a pas)."""
        return cls.objects.filter(is_current=True).first()


class Poste(models.TextChoices):
    AU = "Autre", "Autre"
    EN = "Enseignant", "Enseignant"
    CH = "Chef d'Établissement", "Chef d'Établissement"
    CE = "Censeur", "Censeur"
    SG = "Surveillant Général", "Surveillant Général"
    ET = "Chargé des études", "Chargé des études"
    CO = "Conseiller d'orientation", "Conseiller d'orientation"
    SS = "Surveillant de secteur", "Surveillant de secteur"
    VJ = "Vigile de jour", "Vigile de jour"
    VN = "Vigile de nuit", "Vigile de nuit"
    IN = "Intendant", "Intendant"
    EC = "Économe", "Économe"
    SE = "Secrétaire", "Secrétaire"
    BI = "Bibliothécaire", "Bibliothécaire"
    IF = "Infirmier", "Infirmier"
    TS = "Technicien de surface", "Technicien de surface"


Poste_Fem = {
    'Censeur': "Censeure",
    'Surveillant Général': "Surveillante Générale",
    'Chargé des études': "Chargée des études",
    'Conseiller d\'orientation': "Conseillère d'orientation",
    'Surveillant de secteur': "Surveillante de secteur",
    'Intendant': "Intendante",
    'Infirmier': "Infirmière",
    'Enseignant': "Enseignante",
    'Technicien de surface': "Technicienne de surface",
}


class Civilite(models.TextChoices):
    MR = "Monsieur", "Monsieur"
    MME = "Madame", "Madame"


def get_current_school_year():
    current = SchoolYear.current()
    if current:
        return current.pk
    return SchoolYear.objects.first().pk


class School(TenantMixin):

    """
    Cette classe définit la table qui va contenir les informations de nos différents établissements
    """
    class Type(models.TextChoices):
        GHS   = "Lycée", "Lycée"
        GHSEN = "GHS", "GHS"
        GSS   = "CES", "CES"
        GSSEN = "GSS", "GSS"
        GBSS  = "CES Bilingue", "CES Bilingue"
        GBHS  = "Lycée Bilingue", "Lycée Bilingue"
        GTSS  = "CETIC", "CETIC"
        GBTSS = "CETIC Bilingue", "CETIC Bilingue"
        GTHS  = "Lycée Technique", "Lycée Technique"
        GBTHS = "Lycée Technique Bilingue", "Lycée Technique Bilingue"
        COL   = "Collège", "Collège"
        COLEN = "College", "College"
        COLB  = "Collège Bilingue", "Collège Bilingue"
        COLP  = "Collège Polyvalent", "Collège Polyvalent"

    nom = models.CharField(verbose_name="Nom", max_length=50)
    name = models.CharField(verbose_name="Name", max_length=50)
    type_ets = models.CharField(choices=Type.choices, verbose_name="Type", default=Type.GSS)
    region = models.CharField(verbose_name="Délégation régionale", max_length=50, default="DÉLÉGATION RÉGIONALE")
    departement = models.CharField(verbose_name="Délégation départementale", max_length=50, default="DÉLÉGATION DÉPARTEMENTALE")
    rgn = models.CharField(verbose_name="Regional delegation", max_length=50, default="REGIONAL DELEGATION")
    dptm = models.CharField(verbose_name="Divisional delegation", max_length=50, default="DIVISIONAL DELEGATION")
    localite = models.CharField(verbose_name="Localité", max_length=50)
    contact = models.CharField(max_length=9, verbose_name="Contact")
    contact1 = models.CharField(max_length=9, verbose_name="Contact1", blank=True, null=True)
    email = models.EmailField(verbose_name="Email", blank=True, null=True)
    pobox = models.CharField(max_length=50, verbose_name="Boîte Postale", blank=True)
    immatriculation = models.CharField(max_length=30, verbose_name="N° Immatriculation", blank=True)
    logo = models.ImageField(upload_to="image/school/", verbose_name="Logo", blank=True, null=True)
    cachet = models.ImageField(upload_to="image/school/", verbose_name="Cachet", blank=True, null=True)
    visa = models.ImageField(upload_to="image/school/", verbose_name="Visa", blank=True, null=True)
    code = models.CharField(max_length=10, verbose_name="Code", unique=True)
    motto = models.CharField(blank=True, null=True, verbose_name="Devise", max_length=40)
    licence = models.DateField(verbose_name="Autorisé Jusqu'au", blank=False)
    with_competences = models.BooleanField(default=True, verbose_name="Inclure les compétences")
    day_start = models.TimeField(default=time(hour=7, minute=30))
    first_break_after = models.IntegerField(choices=((2, 2), (3, 3)), default=3)
    second_break_after = models.IntegerField(choices=((4, 4), (5, 5), (6, 6)), default=5)
    nb_plages = models.IntegerField(choices=((6, 6), (7, 7), (8, 8), (9, 9)), default=8)
    plage_duration = models.IntegerField(choices=((50, 50), (55, 55), (60, 60)), default=55)
    first_break_duration = models.IntegerField(choices=((10, 10), (15, 15), (20, 20), (25, 25), (30, 30)), default=15)
    second_break_duration = models.IntegerField(choices=((10, 10), (15, 15), (20, 20), (25, 25), (30, 30)), default=30)
    mergedprogrammations = models.BooleanField(default=False, verbose_name="Programmations Combinées")
    cachets_numeriques = models.JSONField(default=dict, blank=True, verbose_name="Cachets numériques")
    last_schoolyear_closed = models.ForeignKey(SchoolYear, on_delete=models.SET_NULL, null=True, blank=True, related_name="school_closed")
    # Année scolaire où l'établissement se trouve RÉELLEMENT. La table globale des années dit ce qui EXISTE ; ce champ
    # dit où EN EST cet établissement. C'est la clôture qui le fait avancer -> aucun décalage silencieux quand l'année
    # courante globale change avant que l'établissement ait clôturé.
    school_year = models.ForeignKey(SchoolYear, on_delete=models.SET_NULL, default=get_current_school_year, null=True, blank=True, related_name="school_started")

    # pour ne retraiter QUE si le fichier a changé
    __original_cachet = None
    __original_visa = None

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.__original_cachet = self.cachet
        self.__original_visa = self.visa

    auto_create_schema = True
    auto_drop_schema = True

    class Meta:
        db_table = '"School"'
        verbose_name = "Etablissement"
        verbose_name_plural = "Etablissements"

    @property
    def establishment_year(self):
        """Année scolaire où l'établissement se trouve RÉELLEMENT. Priorité à School.school_year ;
        repli sur le helper global si le champ n'est pas encore renseigné."""
        from osm.utils import school_year as global_year
        if self.school_year_id:
            from archives.services import YearClosure
            year_closure = YearClosure.objects.filter(school_year=self.school_year.libelle).first()
            if not year_closure or (year_closure and year_closure.status != YearClosure.Status.CLOSED):
                return self.school_year.libelle
        return global_year()

    def save(self, *args, **kwargs):
        # Traite chaque image (détourage + autocrop) UNIQUEMENT si elle a changé.
        self._process_stamp_field('cachet', self.__original_cachet)
        self._process_stamp_field('visa', self.__original_visa)
        super().save(*args, **kwargs)
        self.__original_cachet = self.cachet
        self.__original_visa = self.visa

    def _process_stamp_field(self, field_name, original):
        from osm.utils import prepare_cachet
        from django.core.files.base import ContentFile
        field = getattr(self, field_name)
        if field and field != original:
            try:
                prepared = prepare_cachet(field)  # BytesIO PNG transparent
                base = field.name.rsplit('.', 1)[0]
                field.save(f"{base}.png", ContentFile(prepared.read()), save=False)
            except Exception:
                pass  # en cas d'échec, on garde l'upload brut

    @property
    def is_year_closed(self):
        current = SchoolYear.current()
        if not current:
            return False
        cloturee = self.last_schoolyear_closed_id == current.id
        date_passee = current.date_cloture and current.date_cloture < timezone.now().date()
        return bool(cloturee or date_passee)

    def __str__(self):
        return self.nom

    def levels(self, cle=None, level=None):
        from classroom.models import Class
        from collections import defaultdict
        from django.db.models import When, Case, Value

        def group(rows, key='niveau'):
            grouped = defaultdict(list)
            if key == 'serie':
                rows = rows.order_by(key)
            for row in rows:
                value = row[key]
                if value is None and level is not None and (None, "---------") not in grouped[row['sub_system']]:
                    grouped[row['sub_system']].insert(0, (None, "---------"))
                if value is not None and (value, value) not in grouped[row['sub_system']]:
                    grouped[row['sub_system']].append((value, value))
            if len(grouped) > 1:
                return list(grouped.items())
            else:
                return grouped[list(grouped.keys())[0]]

        niveaux_premier_cycle_esg_fr = ["Sixième", "Cinquième", "Quatrième", "Troisième"]
        niveaux_premier_cycle_est_fr = ["1ère Année", "2ème Année", "3ème Année", "4ème Année"]
        niveaux_premier_cycle_esg_en = ["From 1", "From 2", "From 3", "From 4", "From 5"]
        niveaux_second_cycle_esg_fr  = ["Seconde", "Première", "Terminale"]
        niveaux_second_cycle_esg_en  = ["Lower Sixth", "Upper Sixth"]
        series_premier_cycle_esg_fr  = ["Bilingue", ]
        series_premier_cycle_esg_en  = ["Arts", "Sciences"]
        series_second_cycle_esg_en   = ["Arts", "Sciences"]
        series_second_cycle_esg_fr   = ["A1", "A2", "A3", "A4", "A5", "ABI", "AC", "B", "C", "D", "E", "SH", "TI"]
        series_premier_cycle_est_fr  = ["MACO", "ESF", "ESCOM"]
        series_second_cycle_est_fr   = ["F4", "IH", "ESF"]
        series_premier_cycle_est_en  = ["ACCOUNTING", ]
        series_second_cycle_est_en   = ["ACCOUNTING", ]
        if self.type_ets == "CES":
            s_niveaux, s_series = niveaux_premier_cycle_esg_fr, series_premier_cycle_esg_fr
        elif self.type_ets == "GSS":
            s_niveaux, s_series = niveaux_premier_cycle_esg_en, series_premier_cycle_esg_en
        elif self.type_ets in ["Collège", "Lycée"]:
            s_niveaux, s_series = (niveaux_premier_cycle_esg_fr + niveaux_second_cycle_esg_fr,
                                   series_premier_cycle_esg_fr + series_second_cycle_esg_fr)
        elif self.type_ets in ("GHS", "College"):
            s_niveaux, s_series = (niveaux_premier_cycle_esg_en + niveaux_second_cycle_esg_en,
                                   series_premier_cycle_esg_en + series_second_cycle_esg_en)
        elif self.type_ets == "CES Bilingue":
            s_niveaux, s_series = (niveaux_premier_cycle_esg_fr + niveaux_premier_cycle_esg_en,
                                   series_premier_cycle_esg_fr + series_premier_cycle_esg_en)
        elif self.type_ets == "Lycée Technique Bilingue":
            s_niveaux, s_series = (
                niveaux_premier_cycle_est_fr + niveaux_second_cycle_esg_fr + niveaux_premier_cycle_esg_en + niveaux_second_cycle_esg_en,
                series_premier_cycle_est_fr + series_second_cycle_est_fr + series_premier_cycle_est_en + series_second_cycle_est_en)
        elif self.type_ets in ["Lycée Bilingue", "Collège Bilingue"]:
            s_niveaux, s_series = (
                niveaux_premier_cycle_esg_fr + niveaux_second_cycle_esg_fr + niveaux_premier_cycle_esg_en + niveaux_second_cycle_esg_en,
                series_premier_cycle_esg_fr + series_second_cycle_esg_fr + series_premier_cycle_esg_en + series_second_cycle_esg_en)
        elif self.type_ets == "CETIC":
            s_niveaux, s_series = niveaux_premier_cycle_est_fr, series_premier_cycle_est_fr
        elif self.type_ets == "CETIC Bilingue":
            s_niveaux, s_series = niveaux_premier_cycle_est_fr + niveaux_premier_cycle_esg_en, series_premier_cycle_est_fr + series_premier_cycle_est_en
        elif self.type_ets == "Lycée Technique":
            s_niveaux, s_series = (niveaux_premier_cycle_est_fr + niveaux_second_cycle_esg_fr,
                                   series_premier_cycle_est_fr + series_second_cycle_est_fr)
        elif self.type_ets == "Collège Polyvalent":
            s_niveaux, s_series = (niveaux_premier_cycle_esg_fr + niveaux_premier_cycle_est_fr + niveaux_second_cycle_esg_fr + niveaux_premier_cycle_esg_en + niveaux_second_cycle_esg_en,
                                   series_premier_cycle_esg_fr + series_second_cycle_esg_fr + series_premier_cycle_est_fr + series_second_cycle_est_fr + series_premier_cycle_esg_en + series_second_cycle_esg_en + series_premier_cycle_est_en + series_second_cycle_est_en)

        fields = ('sub_system', 'niveau', 'serie') if not cle else (
            ('sub_system', 'niveau') if cle == 'niveau' else ('sub_system', 'serie'))
        if level:
            qs = (
                Class.objects.order_by_niveau().filter(niveau=level).annotate(sub_system=Case(
                    When(subsystem="ESG-FR", then=Value("Enseignement Général Francophone")),
                    When(subsystem="ESG-EN", then=Value("Enseignement Général Anglophone")),
                    When(subsystem="EST-FR", then=Value("Enseignement Technique Francophone")),
                    When(subsystem="EST-EN", then=Value("Enseignement Technique Anglophone")),
                )).values(*fields).distinct()
            )
        else:
            qs = (
                Class.objects.order_by_niveau().annotate(sub_system=Case(
                    When(subsystem="ESG-FR", then=Value("Enseignement Général Francophone")),
                    When(subsystem="ESG-EN", then=Value("Enseignement Général Anglophone")),
                    When(subsystem="EST-FR", then=Value("Enseignement Technique Francophone")),
                    When(subsystem="EST-EN", then=Value("Enseignement Technique Anglophone")),
                )).values(*fields).distinct()
            )
        if not cle:
            return group(qs), group(qs, key='serie')
        else:
            return group(qs, key=cle)

    @property
    def chef(self):
        if self.type_ets in ["Lycée", "Lycée Bilingue", "Lycée Technique"]:
            return "Proviseur"
        elif self.type_ets in ["CES", "CETIC", "CES Bilingue"]:
            return "Directeur"
        return "Principal"

    def school_to_dict(self):
        return {
            'nom': self.nom,
            'name': self.name,
            'logo': self.logo if self.logo else "static/image/no_image.jpg",
            'cachet': self.cachet,
            'visa': self.visa,
            'motto': self.motto if self.motto else "",
            'immatriculation': self.immatriculation,
            'pobox': self.pobox,
            'region': self.region,
            'rgn': self.rgn,
            'departement': self.departement,
            'localite': self.localite,
            'dptm': self.dptm,
            'contact': self.contact,
            'po_box': self.pobox if self.pobox else "/",
            'type': self.type_ets,
            'chef': self.chef
        }

    @property
    def kind_numbers(self):
        from student.models import Student
        g = Student.objects.filter(sexe="Garçon").count()
        f = Student.objects.filter(sexe="Fille").count()
        kind = ""
        if f > 0:
            kind += "Une Fille" if f == 1 else f"{f} Filles"
            if g > 0:
                kind += ", "
        if g > 0:
            kind += "Un Garçon" if g == 1 else f"{g} Garçons"
        return kind

    @property
    def effectif(self):
        from student.models import Student
        return Student.objects.count()


class User(AbstractUser):
    school = models.ForeignKey(School, null=True, on_delete=models.CASCADE, verbose_name="Etablissement")
    is_admin = models.BooleanField(default=False, verbose_name="Administrateur")
    civilite = models.CharField(verbose_name="Civilité", default=Civilite.MR, choices=Civilite.choices)
    contact = models.CharField(verbose_name="Contact", max_length=9)
    poste = models.CharField(choices=Poste.choices, default=Poste.AU)
    droits = models.CharField(blank=True, null=True)
    skip_staff_signal = models.BooleanField(default=False)
    theme = models.CharField(default="blue")
    # --- super administrateur (bras droit opérationnel du chef) ---
    is_super_admin = models.BooleanField(default=False,
        help_text="Peut archiver/clôturer une année et désigner les responsables financiers. Est désigné par le chef.")
    named_super_admin_by = models.ForeignKey("self", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="super_admins_named")
    named_super_admin_at = models.DateTimeField(null=True, blank=True)
    # --- responsable financier ---
    is_financial_user = models.BooleanField(default=False, help_text="Autorisé à utiliser le module financier.")
    named_financial_user_by = models.ForeignKey("self", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="financial_users_named")
    named_financial_user_at = models.DateTimeField(null=True, blank=True)

    @property
    def is_min_admin(self):
        if self.is_principal or self.is_super_admin or self.is_admin:
            return True
        return False

    @property
    def is_principal(self):
        return self.poste == "Chef d'Établissement"

    @property
    def is_titulaire(self):
        staff_member = self.staff_member
        if staff_member.titulaire.exists():
            return True
        else:
            return False

    @property
    def post(self):
        if self.poste == "Chef d'Établissement":
            return self.school.chef
        if self.civilite == Civilite.MME:
            return Poste_Fem.get(self.poste, self.poste)
        return self.poste

    @property
    def full_name(self):
        civilite = "M." if self.civilite == Civilite.MR else "Mme."
        return civilite + " " + (self.last_name + " " + self.first_name if self.first_name else self.last_name)

    def __str__(self):
        return self.username


class Domain(DomainMixin):
    pass


class TrancheHoraire(models.Model):
    school = models.ForeignKey(School, on_delete=models.CASCADE, related_name="tranches_horaires")
    number = models.IntegerField()
    start = models.TimeField()
    end = models.TimeField()
    is_cours = models.BooleanField(default=True)

    class Meta:
        ordering = ["number"]
        db_table = '"TrancheHoraire"'
        constraints = [
            models.UniqueConstraint(fields=('school', 'number'), name='unique_school_number'),
        ]

    @property
    def debut(self):
        minutes_start = self.start.minute if self.start.minute >= 10 else f"0{self.start.minute}"
        return f"{self.start.hour}h{minutes_start}"

    @property
    def fin(self):
        minutes_end = self.end.minute if self.end.minute >= 10 else f"0{self.end.minute}"
        return f"{self.end.hour}h{minutes_end}"

    @property
    def start_end(self):
        return f"{self.debut} - {self.fin}"
