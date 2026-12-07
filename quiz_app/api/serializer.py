from rest_framework import serializers, status
from rest_framework.exceptions import APIException

from quiz_app.models import Quiz, QuizAnswer, QuizAttempt
from vocabulary_app.api.serializer import VocabularyConceptSerializer
from vocabulary_app.models import Language, VocabularyConcept


# User can see all his quizzes:
class GetQuizSerializer(serializers.ModelSerializer):
    quiz_id = serializers.IntegerField(source="id", read_only=True)
    concepts = serializers.SerializerMethodField()
    concepts_count = serializers.SerializerMethodField()
    language_name = serializers.CharField(source="target_language.language_name", read_only=True)

    class Meta:
        model = Quiz
        fields = (
            "quiz_id",
            "quiz_name",
            "target_language",
            "concepts",
            "concepts_count",
            "language_name",
            "created_at",
            "updated_at",
        )

    # This method filter Quiz and show native language and target language
    # Otherwise if you cancel the word(target language)you will get error.
    def get_valid_concepts(self, obj):
        return obj.concepts.filter(
            translations__language=obj.native_language
        ).filter(
            translations__language=obj.target_language
        )

    def get_concepts(self, obj):
        concepts = self.get_valid_concepts(obj)
        serializer = VocabularyConceptSerializer(
            concepts,
            many=True,
            context={
                "request": self.context["request"],
                "language": obj.target_language.id,
            },
        )
        return serializer.data

    def get_concepts_count(self, obj):
        return self.get_valid_concepts(obj).count()

# POST for create quiz:
class QuizSerializer(serializers.ModelSerializer):
    target_language = serializers.PrimaryKeyRelatedField(
        queryset=Language.objects.all()
    )
    quiz_id = serializers.IntegerField(source="id", read_only=True)
    concepts = serializers.PrimaryKeyRelatedField(
        queryset=VocabularyConcept.objects.all(),
        many=True,
        required=False,
    )

    concepts_count = serializers.SerializerMethodField()

    answers = VocabularyConceptSerializer(
        many=True,
        read_only=True
    )

    class Meta:
        model = Quiz
        fields = [
            "quiz_id",
            "quiz_name",
            "concepts",
            "concepts_count",
            "target_language",
            "answers",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["created_at", "updated_at"]

    def get_concepts_count(self, obj):
        return obj.concepts.count()

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        request = self.context.get("request")
        if request:
            self.fields["concepts"].queryset = VocabularyConcept.objects.filter(
                user=request.user
            )

    def validate(self, attrs):
        user = self.context["request"].user
        target_language = attrs["target_language"]
        quiz_name = attrs["quiz_name"]

        exist = Quiz.objects.filter(
            user=user,
            target_language=target_language,
            quiz_name__iexact=quiz_name,
            ).exists()

        if exist:
            # Custom error
            raise ConflictError()

        return attrs

    def create(self, validated_data):
        user = self.context["request"].user

        concepts = validated_data.pop("concepts")
        target_language = validated_data.pop("target_language")

        native_language = user.user_languages.native_language

        quiz = Quiz.objects.create(
            user=user,
            native_language=native_language,
            target_language=target_language,
            **validated_data,
        )

        quiz.concepts.set(concepts)
        return quiz

class UpdateQuizSerializer(serializers.ModelSerializer):
    class Meta:
        model = Quiz
        fields = ["quiz_name"]


class QuizAnswerSerializer(serializers.ModelSerializer):
    source_word = serializers.SerializerMethodField()
    class Meta:
        model = QuizAnswer
        fields = [
            "id",
            "attempt",
            "concept",
            "source_word",
            "user_answer",
            "correct_answer",
            "is_correct",
        ]

    def get_source_word(self, obj):
        attempt = obj.attempt
        quiz = attempt.quiz
        language_id = quiz.native_language_id
        if attempt.direction == QuizAttempt.Direction.REVERSE:
            language_id = quiz.target_language_id

        return (
            obj.concept.translations
            .filter(language_id=language_id)
            .values_list("word", flat=True)
            .first()
        )

# User can see list of his all quizzes which he did
class QuizAttemptListSerializer(serializers.ModelSerializer):
    score = serializers.ReadOnlyField()
    direction = serializers.CharField(
        source="get_direction_display",
        read_only=True
    )

    class Meta:
        model = QuizAttempt
        fields = [
            "id",
            "direction",
            "user",
            "quiz",
            "started_at",
            "finished_at",
            "score",
        ]

# User can see details from every quiz
class QuizAttemptDetailSerializer(serializers.ModelSerializer):
    answers = QuizAnswerSerializer(many=True, read_only=True)

    class Meta:
        model = QuizAttempt
        fields = "__all__"


class ConflictError(APIException):
    status_code = status.HTTP_409_CONFLICT
    default_detail = "Das Quiz existiert bereits."
