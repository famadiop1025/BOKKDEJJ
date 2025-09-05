from rest_framework import viewsets, permissions
from django.contrib.auth.models import User
from .models import MenuItem, Ingredient, CustomDish, Order, Restaurant, Base
from .serializers import (
    MenuItemSerializer, IngredientSerializer, CustomDishSerializer, OrderSerializer, UserSerializer, UserRegisterSerializer, CustomTokenObtainPairSerializer, RestaurantSerializer, BaseSerializer
)
from rest_framework.permissions import BasePermission, SAFE_METHODS
from rest_framework.decorators import action, api_view, permission_classes
from rest_framework.response import Response
from rest_framework.parsers import MultiPartParser, FormParser
from rest_framework import status
from rest_framework_simplejwt.tokens import RefreshToken
from rest_framework_simplejwt.views import TokenObtainPairView
from pyfcm import FCMNotification
from .models import UserProfile

class IsAdminOrReadOnly(BasePermission):
    def has_permission(self, request, view):
        if request.method in SAFE_METHODS:
            return True
        # Vérifier que l'utilisateur est authentifié et a un profil admin
        if not request.user.is_authenticated:
            return False
        try:
            return hasattr(request.user, 'userprofile') and request.user.userprofile.role == 'admin'
        except:
            return False

class UserViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = User.objects.all()
    serializer_class = UserSerializer
    permission_classes = [permissions.IsAuthenticated]

    @action(detail=False, methods=['post'], url_path='set_fcm_token')
    def set_fcm_token(self, request):
        user = request.user
        token = request.data.get('fcm_token')
        if not token:
            return Response({'error': 'Token FCM manquant'}, status=400)
        
        # Vérifier que l'utilisateur a un profil
        try:
            if hasattr(user, 'userprofile'):
                user.userprofile.fcm_token = token
                user.userprofile.save()
            else:
                # Créer le profil s'il n'existe pas
                from .models import UserProfile
                profile = UserProfile.objects.create(user=user, fcm_token=token)
            return Response({'message': 'Token FCM mis à jour'})
        except Exception as e:
            return Response({'error': f'Erreur lors de la mise à jour: {str(e)}'}, status=500)

class MenuItemViewSet(viewsets.ModelViewSet):
    queryset = MenuItem.objects.all()
    serializer_class = MenuItemSerializer
    permission_classes = [IsAdminOrReadOnly]
    parser_classes = [MultiPartParser, FormParser]

    @action(detail=True, methods=['post'])
    def upload_image(self, request, pk=None):
        menu_item = self.get_object()
        if 'image' in request.FILES:
            menu_item.image = request.FILES['image']
            menu_item.save()
            return Response({
                'message': 'Image uploadée avec succès',
                'image_url': request.build_absolute_uri(menu_item.image.url) if menu_item.image else None
            })
        return Response({'error': 'Aucune image fournie'}, status=400)

class IngredientViewSet(viewsets.ModelViewSet):
    queryset = Ingredient.objects.all()
    serializer_class = IngredientSerializer
    permission_classes = [IsAdminOrReadOnly]
    parser_classes = [MultiPartParser, FormParser]

    @action(detail=True, methods=['post'])
    def upload_image(self, request, pk=None):
        ingredient = self.get_object()
        if 'image' in request.FILES:
            ingredient.image = request.FILES['image']
            ingredient.save()
            return Response({
                'message': 'Image uploadée avec succès',
                'image_url': request.build_absolute_uri(ingredient.image.url) if ingredient.image else None
            })
        return Response({'error': 'Aucune image fournie'}, status=400)

class CustomDishViewSet(viewsets.ModelViewSet):
    queryset = CustomDish.objects.all()
    serializer_class = CustomDishSerializer
    permission_classes = [permissions.IsAuthenticatedOrReadOnly]

    def get_serializer_context(self):
        context = super().get_serializer_context()
        context['request'] = self.request
        return context
    
    def get_queryset(self):
        """Filtrer les plats personnalisés selon l'utilisateur"""
        if self.request.user.is_authenticated:
            # Si l'utilisateur est admin, voir tous les plats
            if hasattr(self.request.user, 'userprofile') and self.request.user.userprofile.role == 'admin':
                return CustomDish.objects.all()
            # Sinon, voir seulement ses propres plats
            return CustomDish.objects.filter(user=self.request.user)
        # Utilisateurs anonymes peuvent seulement voir les plats publics
        return CustomDish.objects.filter(is_public=True) if hasattr(CustomDish, 'is_public') else CustomDish.objects.none()

class OrderViewSet(viewsets.ModelViewSet):
    queryset = Order.objects.all()
    serializer_class = OrderSerializer
    permission_classes = [permissions.AllowAny]

    def get_serializer_context(self):
        context = super().get_serializer_context()
        context['request'] = self.request
        return context
    
    def get_queryset(self):
        """Filtrer les commandes selon l'utilisateur"""
        if self.request.user.is_authenticated:
            # Si l'utilisateur est admin ou personnel, voir toutes les commandes
            try:
                if hasattr(self.request.user, 'userprofile') and self.request.user.userprofile.role in ['admin', 'personnel', 'chef']:
                    return Order.objects.all()
            except:
                pass
            # Sinon, voir seulement ses propres commandes
            return Order.objects.filter(user=self.request.user)
        # Pour les utilisateurs anonymes, permettre l'accès via le paramètre phone
        phone = self.request.GET.get('phone')
        if phone:
            return Order.objects.filter(phone=phone, user=None)
        return Order.objects.none()

    @action(detail=False, methods=['get'], url_path='panier')
    def get_panier(self, request):
        user = request.user if request.user.is_authenticated else None
        phone = request.GET.get('phone')
        
        if user:
            # Utilisateur connecté
            panier = Order.objects.filter(user=user, status='panier').first()
        elif phone:
            # Utilisateur anonyme avec numéro de téléphone
            panier = Order.objects.filter(phone=phone, user=None, status='panier').first()
        else:
            # Aucune identification
            return Response({'panier': None})
            
        if not panier:
            return Response({'panier': None})
        serializer = self.get_serializer(panier)
        return Response({'panier': serializer.data})

    @action(detail=True, methods=['post'], url_path='valider')
    def valider_panier(self, request, pk=None):
        order = self.get_object()
        if order.status != 'panier':
            return Response({'error': 'Commande déjà validée'}, status=400)
        order.status = 'en_attente'
        order.save()
        # Envoi notification push si possible
        user = order.user
        if user and hasattr(user, 'userprofile'):
            try:
                if user.userprofile.fcm_token:
                    push_service = FCMNotification(api_key='VOTRE_CLE_FCM')
                    push_service.notify_single_device(
                        registration_id=user.userprofile.fcm_token,
                        message_title="Commande validée !",
                        message_body=f"Votre commande #{order.id} a été validée et est en attente de préparation."
                    )
            except Exception as e:
                print(f"Erreur envoi notification FCM: {e}")
        serializer = self.get_serializer(order)
        return Response({'commande': serializer.data, 'message': 'Commande validée'})

    @action(detail=True, methods=['post'], url_path='update-status')
    def update_status(self, request, pk=None):
        """Mettre à jour le statut d'une commande"""
        order = self.get_object()
        new_status = request.data.get('status')
        
        if not new_status:
            return Response({'error': 'Statut requis'}, status=400)
        
        if new_status not in dict(Order.STATUS_CHOICES):
            return Response({'error': 'Statut invalide'}, status=400)
        
        order.status = new_status
        order.save()
        
        # Envoi notification push si possible
        user = order.user
        if user and hasattr(user, 'userprofile'):
            try:
                if user.userprofile.fcm_token:
                    push_service = FCMNotification(api_key='VOTRE_CLE_FCM')
                    status_text = dict(Order.STATUS_CHOICES)[new_status]
                    push_service.notify_single_device(
                        registration_id=user.userprofile.fcm_token,
                        message_title="Mise à jour de commande",
                        message_body=f"Votre commande #{order.id} est maintenant {status_text}."
                    )
            except Exception as e:
                print(f"Erreur envoi notification FCM: {e}")
        
        serializer = self.get_serializer(order)
        return Response({
            'commande': serializer.data,
            'message': f'Statut mis à jour vers {new_status}'
        })

    def update(self, request, *args, **kwargs):
        order = self.get_object()
        
        # Vérifier les permissions
        if not self._can_modify_order(request, order):
            return Response({'error': 'Permission refusée'}, status=403)
        
        if order.status != 'panier':
            return Response({'error': 'Impossible de modifier une commande validée'}, status=400)
        return super().update(request, *args, **kwargs)

    def partial_update(self, request, *args, **kwargs):
        order = self.get_object()
        
        # Vérifier les permissions
        if not self._can_modify_order(request, order):
            return Response({'error': 'Permission refusée'}, status=403)
        
        if order.status != 'panier':
            return Response({'error': 'Impossible de modifier une commande validée'}, status=400)
        return super().partial_update(request, *args, **kwargs)

    def destroy(self, request, *args, **kwargs):
        order = self.get_object()
        
        # Vérifier les permissions
        if not self._can_modify_order(request, order):
            return Response({'error': 'Permission refusée'}, status=403)
        
        if order.status != 'panier':
            return Response({'error': 'Impossible de supprimer une commande validée'}, status=400)
        return super().destroy(request, *args, **kwargs)
    
    def _can_modify_order(self, request, order):
        """Vérifier si l'utilisateur peut modifier cette commande"""
        # Le personnel peut modifier toutes les commandes
        if request.user.is_authenticated:
            try:
                if hasattr(request.user, 'userprofile') and request.user.userprofile.role in ['admin', 'personnel', 'chef']:
                    return True
            except:
                pass
            # L'utilisateur connecté peut modifier ses propres commandes
            if order.user == request.user:
                return True
        
        # Utilisateur anonyme peut modifier sa commande via le téléphone
        phone = request.data.get('phone') or request.GET.get('phone')
        if phone and order.phone == phone and order.user is None:
            return True
        
        return False

    def create(self, request, *args, **kwargs):
        # Log pour debug
        print(f"[DEBUG ORDERS CREATE] Data reçue: {request.data}")
        print(f"[DEBUG ORDERS CREATE] Headers: {request.headers}")
        print(f"[DEBUG ORDERS CREATE] User: {request.user}")
        
        serializer = self.get_serializer(data=request.data)
        if not serializer.is_valid():
            print(f"[DEBUG ORDERS CREATE] Erreurs de validation: {serializer.errors}")
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        
        order = serializer.save()
        print(f"[DEBUG ORDERS CREATE] Commande créée avec succès: {order.id}")
        return Response(serializer.data, status=status.HTTP_201_CREATED)

    def list(self, request, *args, **kwargs):
        # Log pour debug
        print(f"[DEBUG ORDERS] Headers reçus: {request.headers}")
        print(f"[DEBUG ORDERS] Token: {request.headers.get('Authorization')}")
        return super().list(request, *args, **kwargs)

class RestaurantViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = Restaurant.objects.all()
    serializer_class = RestaurantSerializer
    permission_classes = [permissions.AllowAny]

class BaseViewSet(viewsets.ModelViewSet):
    queryset = Base.objects.filter(disponible=True)
    serializer_class = BaseSerializer
    permission_classes = [IsAdminOrReadOnly]

    def get_queryset(self):
        return Base.objects.filter(disponible=True)

class CustomTokenObtainPairView(TokenObtainPairView):
    serializer_class = CustomTokenObtainPairSerializer

    def post(self, request, *args, **kwargs):
        import logging
        logger = logging.getLogger(__name__)
        logger.error(f"Payload reçu (connexion): {request.data}")
        print(f"[DEBUG TOKEN] Payload reçu: {request.data}")
        response = super().post(request, *args, **kwargs)
        if response.status_code != 200:
            logger.error(f"Erreur connexion: {response.data}")
            print(f"[DEBUG TOKEN] Erreur: {response.data}")
        return response

@api_view(['POST'])
@permission_classes([permissions.AllowAny])
def register(request):
    serializer = UserRegisterSerializer(data=request.data)
    if serializer.is_valid():
        user = serializer.save()
        refresh = RefreshToken.for_user(user)
        return Response({
            'access': str(refresh.access_token),
            'refresh': str(refresh),
        }, status=status.HTTP_201_CREATED)
    # Ajout de logs détaillés
    import logging
    logger = logging.getLogger(__name__)
    logger.error(f"Erreur d'inscription: {serializer.errors}")
    print(f"[DEBUG REGISTER] Erreurs serializer: {serializer.errors}")
    return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

@api_view(['POST'])
@permission_classes([permissions.AllowAny])
def upload_image(request):
    """Endpoint général pour uploader des images"""
    try:
        if 'image' not in request.FILES:
            return Response({'error': 'Aucune image fournie'}, status=400)
        
        image_file = request.FILES['image']
        model_type = request.data.get('model_type', 'menu')  # menu, ingredient, base
        item_id = request.data.get('item_id')
        
        if not item_id:
            return Response({'error': 'ID de l\'élément manquant'}, status=400)
        
        # Déterminer le modèle à mettre à jour
        if model_type == 'menu':
            try:
                item = MenuItem.objects.get(id=item_id)
                item.image = image_file
                item.save()
                return Response({
                    'message': 'Image uploadée avec succès',
                    'image_url': request.build_absolute_uri(item.image.url) if item.image else None,
                    'model_type': 'menu',
                    'item_id': item_id
                })
            except MenuItem.DoesNotExist:
                return Response({'error': 'Plat non trouvé'}, status=404)
        
        elif model_type == 'ingredient':
            try:
                item = Ingredient.objects.get(id=item_id)
                item.image = image_file
                item.save()
                return Response({
                    'message': 'Image uploadée avec succès',
                    'image_url': request.build_absolute_uri(item.image.url) if item.image else None,
                    'model_type': 'ingredient',
                    'item_id': item_id
                })
            except Ingredient.DoesNotExist:
                return Response({'error': 'Ingrédient non trouvé'}, status=404)
        
        elif model_type == 'base':
            try:
                item = Base.objects.get(id=item_id)
                item.image = image_file
                item.save()
                return Response({
                    'message': 'Image uploadée avec succès',
                    'image_url': request.build_absolute_uri(item.image.url) if item.image else None,
                    'model_type': 'base',
                    'item_id': item_id
                })
            except Base.DoesNotExist:
                return Response({'error': 'Base non trouvée'}, status=404)
        
        else:
            return Response({'error': 'Type de modèle non supporté'}, status=400)
            
    except Exception as e:
        return Response({'error': f'Erreur lors de l\'upload: {str(e)}'}, status=500)

@api_view(['POST'])
@permission_classes([permissions.AllowAny])
def pin_login(request):
    """Connexion par PIN pour le personnel"""
    pin = request.data.get('pin')
    if not pin:
        return Response({'error': 'PIN requis'}, status=400)
    
    try:
        # Chercher un utilisateur avec ce PIN exact ou qui a ce PIN comme suffixe de téléphone
        # On peut aussi ajouter un champ pin_code dédié dans UserProfile pour plus de sécurité
        user_profile = None
        
        # Option 1: Chercher par PIN exact s'il y a un champ pin_code
        if hasattr(UserProfile, 'pin_code'):
            user_profile = UserProfile.objects.filter(pin_code=pin).first()
        
        # Option 2: Fallback sur les derniers chiffres du téléphone
        if not user_profile:
            # Rechercher uniquement les profils du personnel (éviter les clients)
            staff_profiles = UserProfile.objects.filter(
                role__in=['admin', 'personnel', 'chef']
            )
            for profile in staff_profiles:
                if profile.phone and profile.phone.endswith(pin):
                    user_profile = profile
                    break
        
        if not user_profile:
            return Response({'error': 'PIN incorrect'}, status=401)
        
        user = user_profile.user
        
        # Vérifier que l'utilisateur est actif
        if not user.is_active:
            return Response({'error': 'Compte désactivé'}, status=401)
        
        refresh = RefreshToken.for_user(user)
        
        return Response({
            'access': str(refresh.access_token),
            'refresh': str(refresh),
            'user': {
                'id': user.id,
                'username': user.username,
                'role': user_profile.role,
                'first_name': user.first_name,
                'last_name': user.last_name,
            }
        })
    except Exception as e:
        print(f"[DEBUG PIN LOGIN] Erreur: {str(e)}")
        return Response({'error': f'Erreur de connexion: {str(e)}'}, status=500)
