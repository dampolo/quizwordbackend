from django.db import transaction
from django.utils import timezone
from django_filters.rest_framework import DjangoFilterBackend
from rest_framework import filters, status, viewsets
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView, View

from quiz_app.api.serializer import (GetQuizSerializer,
                                     QuizAttemptDetailSerializer,
                                     QuizAttemptListSerializer, QuizSerializer,
                                     UpdateQuizSerializer)
from quiz_app.models import Quiz, QuizAnswer, QuizAttempt
from vocabulary_app.api.serializer import VocabularyConceptSerializer, VocabularyConceptMultipleChoiceSerializer
from vocabulary_app.models import VocabularyConcept, VocabularyWord
from django.shortcuts import get_object_or_404

# Use can see all his quizes


class QuizViewSet(viewsets.ModelViewSet):
    queryset = Quiz.objects.all()
    serializer_class = QuizSerializer
    filter_backends = [DjangoFilterBackend, filters.SearchFilter]
    filterset_fields = {"target_language": ["exact"]}

    # User can see only his quizzes
    def get_queryset(self):
        return Quiz.objects.filter(user=self.request.user)

    def perform_create(self, serializer):
        serializer.save()

    def get_serializer_class(self):
        if self.action in ["list", "retrieve"]:
            return GetQuizSerializer

        if self.action in ["update", "partial_update"]:
            return UpdateQuizSerializer

        return QuizSerializer

    def retrieve(self, request, *args, **kwargs):
        quiz = self.get_object()

        is_flipcard = (
            request.query_params.get("is_flipcard", "false").lower() == "true"
        )

        if is_flipcard:
            request.user.last_flipcard_quiz = quiz
            request.user.save(update_fields=["last_flipcard_quiz"])

        serializer = self.get_serializer(quiz)

        return Response(serializer.data)


class QuizAttemptViewSet(viewsets.ModelViewSet):
    def get_queryset(self):
        queryset = QuizAttempt.objects.filter(user=self.request.user)

        quiz_id = self.request.query_params.get("quiz_id")
        if quiz_id:
            queryset = queryset.filter(quiz_id=quiz_id)

        return queryset

    def get_serializer_class(self):
        if self.action == "list":
            return QuizAttemptListSerializer

        return QuizAttemptDetailSerializer


class QuizSubmitAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, quiz_id):
        quiz = Quiz.objects.get(
            id=quiz_id,
            user=request.user
        )

        direction = request.data.get("direction")

        target_language = quiz.target_language
        native_language = quiz.native_language

        answers = request.data.get("answers", [])

        attempt = QuizAttempt.objects.create(
            user=request.user,
            quiz=quiz
        )

        results = []

        for answer in answers:
            concept_id = answer.get("id")
            user_answer = answer.get("answer", "")

            concept = VocabularyConcept.objects.get(
                id=concept_id,
                user=request.user
            )

            source_word = concept.translations.get(
                language=native_language
            )

            target_word = concept.translations.get(
                language=target_language
            )
            print("Direction: ", direction)

            if direction == QuizAttempt.Direction.FORWARD:
                question_word = source_word
                correct_answer = target_word.word
                rank_word = target_word
            else:
                question_word = target_word
                correct_answer = source_word.word
                rank_word = source_word

            is_correct = correct_answer == user_answer

            QuizAnswer.objects.create(
                attempt=attempt,
                concept=concept,
                user_answer=user_answer,
                correct_answer=correct_answer,
                is_correct=is_correct
            )

            UpdateRank.update_rank(rank_word, is_correct, direction)

            results.append({
                "word_id": concept.id,
                "source_word": question_word.word,
                "user_answer": user_answer,
                "correct_answer": correct_answer,
                "is_correct": is_correct,
            })

        attempt.finished_at = timezone.now()
        attempt.direction = direction
        attempt.save()

        return Response({
            "attempt_id": attempt.id,
            "quiz_id": quiz.id,
            "score": attempt.score,
            "results": results
        })


class UpdateRank:
    @staticmethod
    def update_rank(word, is_correct, direction):
        if direction == QuizAttempt.Direction.FORWARD:
            if is_correct:
                word.rank += 1
            else:
                word.rank -= 1
            word.save(update_fields=["rank"])
        else:
            if is_correct:
                word.rank += 1
            else:
                word.rank -= 1
            word.save(update_fields=["rank"])


class LastQuizView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        user = request.user

        last_quiz = QuizAttempt.objects.filter(
            user=user).order_by("-started_at").first()

        if last_quiz is None:
            return Response(
                {
                    "code": "NO_QUIZ_ATTEMPT",
                    "detail": "Du hast noch kein Quiz gespielt.",
                },
                status=status.HTTP_404_NOT_FOUND
            )

        quiz = last_quiz.quiz

        serializer = GetQuizSerializer(
            quiz,
            context={'request': request}
        )

        return Response(serializer.data)


class LastFlipcardQuizView(APIView):
    def get(self, request):
        quiz = request.user.last_flipcard_quiz

        if quiz is None:
            return Response(
                {
                    "code": "NO_LAST_FLIPCARD_QUIZ",
                    "detail": "Du hast noch kein Quiz erstellt.",
                },
                status=status.HTTP_404_NOT_FOUND,
            )

        serializer = GetQuizSerializer(
            quiz,
            context={"request": request},
        )

        return Response(
            serializer.data,
        )


class RandomFlipcardQuizView(APIView):
    def get(self, request):
        language_id = request.query_params.get("language")

        quizzes = Quiz.objects.filter(user=request.user)

        if language_id:
            quizzes = quizzes.filter(target_language_id=language_id)

        quiz = quizzes.order_by("?").first()

        if quiz is None:
            return Response(
                {
                    "code": "NO_RANDOM_FLIPCARD_QUIZ",
                    "detail": "Kein passendes Quiz gefunden.",
                },
                status=status.HTTP_404_NOT_FOUND,
            )

        serializer = GetQuizSerializer(
            quiz,
            context={"request": request},
        )

        return Response(serializer.data)

# Random quiz with 5 words.


class CreateRandomQuizView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        language_id = request.query_params.get("language")
        try:
            language_id = int(language_id)
        except (TypeError, ValueError):
            return Response(
                {
                    "code": "INVALID_QUIZ_LANGUAGE",
                    "detail": "Bitte eine gültige Sprach-ID angeben.",
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        user = request.user

        native_language = user.user_languages.native_language

        native_concept_ids = VocabularyWord.objects.filter(
            language=native_language,
            concept__user=user,
        ).values_list("concept_id", flat=True)

        target_words = VocabularyWord.objects.filter(
            language_id=language_id,
            concept_id__in=native_concept_ids,
        )

        required_count = 5
        concepts = VocabularyConcept.objects.filter(
            id__in=target_words.values_list("concept_id", flat=True)
        ).order_by("?")[:required_count]

        concept_ids = [concept.id for concept in concepts]
        if len(concept_ids) < required_count:
            return Response(
                {
                    "code": "NOT_ENOUGH_QUIZ_WORDS",
                    "required_count": required_count,
                    "detail": f"Für dieses Sprachpaar werden mindestens {required_count} Konzepte benötigt.",
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        serializer = QuizSerializer(
            data={
                "quiz_name": request.data.get(
                    "quiz_name", f"Random Quiz {timezone.localtime():%d.%m.%Y %H:%M:%S}"
                ),
                "target_language": language_id,
                "concepts": concept_ids,
            },
            context={"request": request},
        )

        serializer.is_valid(raise_exception=True)
        with transaction.atomic():
            serializer.save()

        return Response(
            serializer.data,
            status=status.HTTP_201_CREATED,
        )


class RandomRepeadWords(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        language_id = request.query_params.get("language")

        user = request.user

        native_language = user.user_languages.native_language

        native_concept_ids = VocabularyWord.objects.filter(
            language=native_language,
            concept__user=user,
        ).values_list("concept_id", flat=True)

        target_words = VocabularyWord.objects.filter(
            language_id=language_id,
            concept_id__in=native_concept_ids,
        )

        concepts = VocabularyConcept.objects.filter(
            id__in=target_words.values_list("concept_id", flat=True)
        ).order_by("?")

        serializer = VocabularyConceptSerializer(
            concepts,
            many=True,
            context={
                "request": request,
                "language": language_id,
            },
        )
        cards = serializer.data
        if not cards:
            return Response(
                {
                    "code": "NO_REPEAT_WORDS",
                    "detail": "Keine Wörter zum Wiederholen vorhanden.",
                },
                status=status.HTTP_404_NOT_FOUND,
            )

        return Response(cards)


class MultipleChoiceQuizView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        language_id = request.query_params.get("language")
        quiz_id = request.query_params.get("id")
        reverse = request.query_params.get("reverse", "").lower() == "true"

        answer_language_id = language_id
        if reverse and language_id is not None:
            answer_language_id = request.user.user_languages.native_language_id

        word_count = VocabularyWord.objects.filter(
            concept__user=request.user,
            language_id=answer_language_id,
        ).count()
        

        if word_count < 50:
            return Response (
                {
                    "detail": "Du hast leider zu wenig Wörter"
                }, status=400
            )

        quiz = get_object_or_404(Quiz, pk=quiz_id, user=request.user)
        concepts = quiz.concepts.all()

        serializer = VocabularyConceptMultipleChoiceSerializer(
            concepts,
            many=True,
            context={
                "request": request,
                "language": language_id,
                "reverse": reverse,
            }
        )

        return Response(

            {
                "quiz_id": quiz_id,
                "concepts": serializer.data,
            }
        )
