from django.db.models import Count, Q
from django_filters.rest_framework import DjangoFilterBackend
from rest_framework import filters, generics, status, viewsets
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.validators import ValidationError

from auth_app.user_language_status import UserLanguageStatus
from vocabulary_app import pagination
from vocabulary_app.api.serializer import (GetCategorySerializer,
                                           LanguageSerializer,
                                           UpdateCategorySerializer,
                                           UserLanguageSerializer,
                                           VocabularyCategorySerializer,
                                           VocabularyConceptSerializer,
                                           VocabularyConceptUpdateSerializer,
                                           VocabularyEntryCreateSerializer,
                                           VocabularySearchSerializer,
                                           VocabularyWordSerializer)
from vocabulary_app.models import (Language, UserLanguages, VocabularyCategory,
                                   VocabularyConcept, VocabularyWord)


class LanguageViewSet(viewsets.ModelViewSet):
    serializer_class = LanguageSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return Language.objects.all()

    def perform_create(self, serializer):
        serializer.save()


class UserLanguageViewSet(generics.RetrieveUpdateAPIView):
    serializer_class = UserLanguageSerializer
    permission_classes = [IsAuthenticated]

    def get_object(self):
        return UserLanguages.objects.get(user=self.request.user)

    def get(self, request, *args, **kwargs):
        try:
            instance = self.get_object()
        except UserLanguages.DoesNotExist:
            return Response({
                "languages_active": False,
            },
                status=status.HTTP_200_OK,
            )

        serializer = self.get_serializer(instance)
        return Response(serializer.data)

    def update(self, request, *args, **kwargs):
        try:
            instance = UserLanguages.objects.get(user=request.user)

            serializer = self.get_serializer(
                instance,
                data=request.data,
                partial=True,
            )

        except UserLanguages.DoesNotExist:
            serializer = self.get_serializer(data=request.data)

        serializer.is_valid(raise_exception=True)
        serializer.save(user=request.user)

        return Response(serializer.data)


class VocabularyCategoryViewSet(viewsets.ModelViewSet):
    serializer_class = VocabularyCategorySerializer
    permission_classes = [IsAuthenticated]
    filter_backends = [DjangoFilterBackend, filters.SearchFilter]
    pagination_class = None
    filterset_fields = {
        "target_language": ["exact"],
        "created_at": ["date"],
    }

    def get_queryset(self):
        user = self.request.user
        user_languages = user.user_languages

        return VocabularyCategory.objects.filter(
            user=user,
            target_language__in=user_languages.learning_languages.all(),
        ).exclude(
            target_language=user_languages.native_language,
        )

    def get_serializer_class(self):
        if self.action in ["list", "retrieve"]:
            return GetCategorySerializer

        if self.action in ["update", "partial_update"]:
            return UpdateCategorySerializer

        return VocabularyCategorySerializer

    def retrieve(self, request, *args, **kwargs):
        instance = self.get_object()
        serializer = self.get_serializer(instance)
        concepts = serializer.get_valid_concepts(instance).order_by("pk")
        paginator = pagination.VocabularyWordsPagination()
        page = paginator.paginate_queryset(concepts, request, view=self)
        concept_serializer = VocabularyConceptSerializer(
            page,
            many=True,
            context={"request": request, "language": instance.target_language_id},
        )
        # Keep category metadata without serializing the complete word list.
        serializer.fields.pop("concepts")
        data = dict(serializer.data)
        data["concepts"] = concept_serializer.data
        data["count"] = paginator.page.paginator.count
        data["next"] = paginator.get_next_link()
        data["previous"] = paginator.get_previous_link()
        return Response(data)

    def perform_create(self, serializer):
        if not UserLanguageStatus.languages_active(self.request.user):
            raise ValidationError({
                "languages": (
                    "Please choose your native language and at least "
                    "one learning language first."
                )
            })
        serializer.save(user=self.request.user)


# CRUD word
class VocabularyWordViewSet(viewsets.ModelViewSet):
    serializer_class = VocabularyWordSerializer
    permission_classes = [IsAuthenticated]

    filter_backends = [DjangoFilterBackend, filters.SearchFilter]
    pagination_class = pagination.VocabularyWordsPagination

    search_fields = ["word"]
    filterset_fields = {
        "language": ["exact"],
        "category": ["exact"],
        "category__target_language": ["exact"],
        "created_at": ["date", "date__gte", "date__lte"],
    }

    def get_queryset(self):
        return VocabularyWord.objects.filter(
            concept__user=self.request.user
        ).order_by("-created_at")


class VocabularyConceptViewSet(viewsets.ModelViewSet):
    permission_classes = [IsAuthenticated]
    pagination_class = pagination.VocabularyWordsPagination

    def get_queryset(self):
        user = self.request.user
        queryset = VocabularyConcept.objects.filter(user=user)

        if self.action != "list":
            return queryset

        user_languages = UserLanguages.objects.filter(user=user).first()

        if user_languages is None:
            return queryset.none()

        native_language = user.user_languages.native_language
        language = self.request.query_params.get("language")

        if language is None:
            learning = user.user_languages.learning_languages.first()

            if learning is None:
                return queryset.none()

            language = learning.id

        return (
            queryset.annotate(
                translation_count=Count(
                    "translations",
                    filter=Q(
                        translations__language_id__in=[
                            native_language.id,
                            int(language),
                        ]
                    ),
                    distinct=True,
                )
            )
            .filter(translation_count=2)
        )

    def get_serializer_context(self):
        context = super().get_serializer_context()

        language = self.request.query_params.get("language")

        if language is None:
            user_languages = UserLanguages.objects.filter(
                user=self.request.user
            ).first()

            if user_languages is None:
                language = None
            else:
                learning = user_languages.learning_languages.first()
                language = learning.id if learning else None
        else:
            language = int(language)

        context["language"] = language
        return context

    def get_serializer_class(self):
        if self.action == "create":
            return VocabularyEntryCreateSerializer
        if self.action in ["update", "partial_update"]:
            return VocabularyConceptUpdateSerializer

        return VocabularyConceptSerializer

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        serializer.save()

        if getattr(serializer, "requires_confirmation", False):
            return Response(
                {
                    "requires_confirmation": True,
                    "confirmation": serializer.confirmation_data,
                },
                status=status.HTTP_200_OK,
            )

        return Response(
            {
                "data": serializer.data,
                "info": getattr(serializer, "info_messages", []),
                "requires_confirmation": False,
            },
            status=status.HTTP_201_CREATED,
        )


class VocabularySearchView(generics.ListAPIView):
    serializer_class = VocabularySearchSerializer
    permission_classes = [IsAuthenticated]

    filter_backends = [filters.SearchFilter]
    search_fields = ["word"]

    def get_queryset(self):
        user = self.request.user

        return (
            VocabularyWord.objects
            .filter(concept__user=user)
            .select_related(
                "concept",
                "language",
            )
        )
